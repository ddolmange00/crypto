"""Pure replayable 7-state lifecycle reducer (Goal.md §5, 123-124).

Lifecycle is ``SEED | PROOF | TREND_ALIVE | EXHAUSTION | EXIT_PENDING | CLOSED |
UNKNOWN_RECONCILE``. It is classified exactly once per tick and injected into every consumer
so no module recomputes runner/exhaustion independently (the V2 same-tick contradiction —
``trade/manage/lifecycle_state.py`` reference only, never imported).

The payoff core (SEED/PROOF/TREND_ALIVE/EXHAUSTION) mirrors the V2 pure classifier: a position
is *proven* once ``favorable_r >= proof_r``; a proven runner stays ``TREND_ALIVE`` while the
trend is aligned and giveback stays within cap, otherwise it is ``EXHAUSTION``. Before proof it
is ``SEED`` inside the fill grace and ``PROOF`` afterwards. The three process states dominate:
an unknown order forces ``UNKNOWN_RECONCILE``, a fully closed position is ``CLOSED``, and an
in-flight exit is ``EXIT_PENDING`` — so a stale payoff read can never mask a reconcile need.

Reducer discipline:

* deterministic and idempotent — same inputs give the same state, and re-feeding the output as
  ``prior`` is a fixpoint (``classify(classify(x)) == classify(x)``);
* two histories are impossible and rejected as illegal transitions: returning to ``SEED`` from
  any non-SEED state (fill grace is monotonic in time), and leaving ``CLOSED`` for the payoff or
  exit core. ``CLOSED`` is terminal for those states but is *not* strictly absorbing: a ghost or
  orphan order observed after close legitimately reopens ``UNKNOWN_RECONCILE`` (a reconcile need,
  never a crash), and that reconcile may return to ``CLOSED`` once resolved.

M10 (2026-07-26) adds the DURABLE side of the same reducer: :class:`LifecyclePendingFacts` is the
restored process state (prior / in-flight exit / fill grace + the pending effect's provenance) and
:func:`classify_lifecycle_transition` reports ``before -> after`` with a journalable
``transition_reason``. The reducer itself is unchanged — ``prior`` still only gates transition
legality — so restoring it cannot alter any decision; it makes the transition ATTRIBUTABLE and makes
a restart resume from the state it left instead of from three literals.
"""

from __future__ import annotations

import math
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from auto_trade.position.models import ManageDecision, TradeCampaignView
    from auto_trade.risk.models import CampaignExposureTarget


class LifecycleState(str, Enum):
    SEED = "seed"
    PROOF = "proof"
    TREND_ALIVE = "trend_alive"
    EXHAUSTION = "exhaustion"
    EXIT_PENDING = "exit_pending"
    CLOSED = "closed"
    UNKNOWN_RECONCILE = "unknown_reconcile"


# proof_r / giveback_cap default 0.5 = V2 ats-validated calibration reused (0-A: documented
# basis, not an intuited constant). Callers may override per style once 09 IC matures.
_DEFAULT_PROOF_R = 0.5
_DEFAULT_GIVEBACK_CAP = 0.5


def _classify_payoff(
    within_grace: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    proof_r: float,
    giveback_cap: float,
) -> LifecycleState:
    if favorable_r is None or not math.isfinite(float(favorable_r)):
        return LifecycleState.SEED if within_grace else LifecycleState.PROOF
    fav = float(favorable_r)
    if fav < proof_r:
        return LifecycleState.SEED if within_grace else LifecycleState.PROOF
    # Proven. Peak unknown/corrupt → giveback unevaluable → cannot confirm a live runner →
    # EXHAUSTION (the same conservative fallback the V2 core takes).
    if max_favorable_r is None or not math.isfinite(float(max_favorable_r)):
        return LifecycleState.EXHAUSTION
    # Normalize the peak against the current favorable read: observation lag can leave the
    # recorded max stale below a fresh ``fav`` (a new high in progress), which is a live runner,
    # not giveback. ``peak >= fav`` afterwards, so giveback is non-negative by construction.
    peak = max(float(max_favorable_r), fav)
    giveback = peak - fav
    if trend_aligned is True and giveback <= giveback_cap:
        return LifecycleState.TREND_ALIVE
    return LifecycleState.EXHAUSTION


def _is_legal_transition(
    prior: Optional[LifecycleState], target: LifecycleState
) -> bool:
    if prior is None or prior is target:
        return True
    if prior is LifecycleState.CLOSED:
        # Terminal for the payoff/exit core, but a ghost/orphan order observed after close
        # legitimately reopens a reconcile need — never a crash. Every other exit is illegal.
        return target is LifecycleState.UNKNOWN_RECONCILE
    if target is LifecycleState.SEED:
        return False  # fill grace is monotonic — SEED is never re-entered
    return True


@dataclass(frozen=True)
class LifecyclePendingFacts:
    """The DURABLE lifecycle inputs a restart must restore (M10 / I10a), read once per tick.

    Before M10 the service passed three literals (``prior=None`` / ``exit_pending=False`` /
    ``within_grace=False``), so a process restart silently forgot every pending state. These are the
    same three inputs plus the PROVENANCE of the pending effect that produced them, all sourced from
    durable state by the app layer (``app.manage_execution``):

    * ``prior`` — the last journaled ``lifecycle_after`` for this position (the only durable history
      of the reducer's own output). ``None`` = no journaled history (a fresh position, an unwired
      journal, or a pre-M10 row) → the reducer skips its transition-legality check exactly as before.
    * ``exit_pending`` — an in-flight risk-reducing exit effect exists for this position (a durable
      REDUCE whose fill has not been recorded). ``within_grace`` — the position is still inside its
      fill grace (no confirmed bar has closed since the first fill).
    * ``pending_effect_id`` / ``pending_action`` / ``pending_since`` / ``resume_disposition`` — WHICH
      durable effect made ``exit_pending`` true and how a restart disposed of it
      (``infra.effect_store.PendingExitEffect``); ``protection_version`` = the monotonic durable
      protection-event count of this position's bracket. All journaled, so "why was this tick
      EXIT_PENDING" is answerable after the fact instead of being invisible.

    Every field defaults to the pre-M10 literal, so ``LifecyclePendingFacts()`` reproduces the old
    behaviour byte-for-byte (the seam is dormant until a caller supplies durable reads).
    """

    prior: Optional[LifecycleState] = None
    exit_pending: bool = False
    # M10 gate input (the S0-1 duplicate-exit guard): the in-flight exit's durable claim instant is
    # KNOWN and still inside the manage protection window — i.e. it is plausibly working right now, so
    # issuing a SECOND partial exit for the same position would be a duplicate reduce (measured: two
    # 50% intents flattened a position, tests/auto_trade/storage/test_manage_pending_restart.py).
    #
    # ``False`` whenever freshness is UNPROVABLE (no in-flight exit, no durable claim instant, or the
    # instant is older than the window) and that direction is deliberate: an orphaned effect has no
    # recovery sweep today (``resume_entry_or_abandon`` covers ENTRY/ADD only,
    # ``terminalize_unknown_orders`` covers UNKNOWN_RECONCILE only), so suppressing on an ageless
    # in-flight row would seal that position's exits for its whole remaining life — strictly worse than
    # the duplicate it would prevent. Fail-OPEN on this axis is the safe direction.
    exit_pending_fresh: bool = False
    within_grace: bool = False
    pending_effect_id: Optional[str] = None
    pending_action: Optional[str] = None
    pending_since: Optional[datetime] = None
    protection_version: Optional[int] = None
    resume_disposition: Optional[str] = None

    def __post_init__(self) -> None:
        if self.prior is not None:
            object.__setattr__(self, "prior", LifecycleState(self.prior))
        for name in ("exit_pending", "exit_pending_fresh", "within_grace"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be boolean")
        if self.exit_pending_fresh and not self.exit_pending:
            # "the in-flight exit is fresh" is meaningless without an in-flight exit — fail closed so a
            # miswired caller cannot suppress a mutation on a phantom pending effect.
            raise ValueError("exit_pending_fresh requires exit_pending")
        for name in ("pending_effect_id", "pending_action", "resume_disposition"):
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string when present")
            object.__setattr__(self, name, value.strip())
        if self.pending_since is not None:
            if (
                self.pending_since.tzinfo is None
                or self.pending_since.utcoffset() is None
            ):
                raise ValueError("pending_since must be timezone-aware")
        if self.protection_version is not None:
            if isinstance(self.protection_version, bool) or not isinstance(
                self.protection_version, int
            ):
                raise ValueError("protection_version must be an int when present")
            if self.protection_version < 0:
                raise ValueError("protection_version must be non-negative")


# ``transition_reason`` vocabulary (journaled verbatim, so the strings are the contract).
TRANSITION_NO_PRIOR = "no_prior"
TRANSITION_UNCHANGED = "unchanged"
TRANSITION_ADVANCED = "advanced"
# The restored prior would make this tick's target an ILLEGAL transition. The reducer's own contract
# raises there; a manage tick must NOT die on it (an exception would strand an open position with no
# protective action this tick), so the transition is re-derived WITHOUT the prior and the anomaly is
# journaled with both states instead of being swallowed. Behaviour is unchanged either way — ``prior``
# only gates legality, never the target state (see :func:`classify_lifecycle`).
TRANSITION_ILLEGAL_PRIOR_IGNORED = "illegal_prior_ignored"


def illegal_prior_reason(prior: LifecycleState, after: LifecycleState) -> str:
    """``illegal_prior_ignored:<prior>-><after>`` — the journaled anomaly label."""
    return f"{TRANSITION_ILLEGAL_PRIOR_IGNORED}:{prior.value}->{after.value}"


@dataclass(frozen=True)
class LifecycleTransition:
    """The reduced ``before -> after`` pair plus WHY (M10 journal provenance).

    ``before`` is the restored durable prior (``None`` when there is no journaled history);
    ``after`` is this tick's classified state; ``transition_reason`` is one of the
    ``TRANSITION_*`` labels (an illegal restored prior carries both states — see
    :func:`illegal_prior_reason`).
    """

    before: Optional[LifecycleState]
    after: LifecycleState
    transition_reason: str

    def __post_init__(self) -> None:
        if self.before is not None and not isinstance(self.before, LifecycleState):
            raise ValueError("before must be a LifecycleState or None")
        if not isinstance(self.after, LifecycleState):
            raise ValueError("after must be a LifecycleState")
        if not isinstance(self.transition_reason, str) or not self.transition_reason.strip():
            raise ValueError("transition_reason must be a non-empty string")


def classify_lifecycle_transition(
    *,
    pending: LifecyclePendingFacts,
    is_closed: bool,
    has_unknown_orders: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    proof_r: float = _DEFAULT_PROOF_R,
    giveback_cap: float = _DEFAULT_GIVEBACK_CAP,
) -> LifecycleTransition:
    """Reduce this tick's lifecycle from the DURABLE pending facts and report the transition.

    Thin wrapper over :func:`classify_lifecycle` (one reducer, no second classification path): it
    feeds the restored ``prior`` / ``exit_pending`` / ``within_grace`` and reports
    ``before -> after`` with a ``transition_reason`` for the journal.

    Restart safety: an illegal restored transition (leaving CLOSED, or re-entering SEED) is a
    HISTORY anomaly, not a reason to abort the protective tick — the target is re-derived without the
    prior and labelled :data:`TRANSITION_ILLEGAL_PRIOR_IGNORED`. This cannot change any decision:
    ``prior`` participates only in the legality check, so the ``after`` state is identical with or
    without it. Every OTHER ``ValueError`` (a corrupt ``proof_r`` / ``giveback_cap``) still raises —
    a distorted payoff core must fail loud.
    """
    kwargs = dict(
        is_closed=is_closed,
        has_unknown_orders=has_unknown_orders,
        exit_pending=pending.exit_pending,
        within_grace=pending.within_grace,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        trend_aligned=trend_aligned,
        proof_r=proof_r,
        giveback_cap=giveback_cap,
    )
    prior = pending.prior
    if prior is None:
        return LifecycleTransition(
            before=None,
            after=classify_lifecycle(prior=None, **kwargs),
            transition_reason=TRANSITION_NO_PRIOR,
        )
    after = classify_lifecycle(prior=None, **kwargs)
    if not _is_legal_transition(prior, after):
        return LifecycleTransition(
            before=prior,
            after=after,
            transition_reason=illegal_prior_reason(prior, after),
        )
    return LifecycleTransition(
        before=prior,
        after=after,
        transition_reason=(
            TRANSITION_UNCHANGED if after is prior else TRANSITION_ADVANCED
        ),
    )


def classify_lifecycle(
    *,
    prior: Optional[LifecycleState] = None,
    is_closed: bool,
    has_unknown_orders: bool,
    exit_pending: bool,
    within_grace: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    proof_r: float = _DEFAULT_PROOF_R,
    giveback_cap: float = _DEFAULT_GIVEBACK_CAP,
) -> LifecycleState:
    """Classify the single lifecycle state for this tick and reject illegal transitions.

    Process states dominate the payoff core in reconcile-safety order: an unknown order is
    resolved before a close is declared, and an in-flight exit is not reclassified as a runner.
    Raises ``ValueError`` on a non-finite/out-of-range ``proof_r``/``giveback_cap`` (silent
    distortion of the payoff core is forbidden) or an impossible transition (leaving CLOSED for
    anything but UNKNOWN_RECONCILE, or re-entering SEED).

    SCOPE OF THE TRANSITION ``ValueError`` (M10, do not over-read it): it is a DIRECT-CALLER
    invariant — a validation surface for this reducer's own contract and its tests. It is NOT reachable
    from the live manage tick, which goes through :func:`classify_lifecycle_transition` and absorbs it
    into a journaled ``illegal_prior_ignored`` transition (a history anomaly must not abort the tick
    that protects an open position). So an illegal restored history is EVIDENCE in production, not an
    exception; only a direct caller of this function sees the raise.
    """
    if not math.isfinite(proof_r) or proof_r <= 0:
        raise ValueError("proof_r must be finite and positive")
    if not math.isfinite(giveback_cap) or giveback_cap < 0:
        raise ValueError("giveback_cap must be finite and non-negative")
    if has_unknown_orders:
        target = LifecycleState.UNKNOWN_RECONCILE
    elif is_closed:
        target = LifecycleState.CLOSED
    elif exit_pending:
        target = LifecycleState.EXIT_PENDING
    else:
        target = _classify_payoff(
            within_grace,
            favorable_r,
            max_favorable_r,
            trend_aligned,
            proof_r,
            giveback_cap,
        )
    if not _is_legal_transition(prior, target):
        raise ValueError(
            f"illegal lifecycle transition {prior} -> {target}"
        )
    return target


def propose_campaign_actions(
    view: TradeCampaignView, target: CampaignExposureTarget,
) -> tuple[ManageDecision, ...]:
    """One pure campaign/decision-revision proposal, consumed outside parent loops.

    Reuses DX05's parent Q/I/R reconciler. A proposal is neither an allocation
    nor a fill/cancel acknowledgement. Repeated input produces identical IDs;
    callers restore actual pending/filled state before proposing again.
    """
    # models imports the existing LifecycleState; keep the reverse dependency local.
    from dataclasses import asdict, replace
    from auto_trade.position.models import (
        ACTION_RISK_ORDER, ACTION_ROUTE, CampaignActionPlan, ManageAction, ManageDecision,
        Priority, ProposedGeometry, Situation, SituationFact, TradeCampaignState, TradeCampaignView,
        campaign_rebalance_bracket_digest,
    )
    from auto_trade.position.priority import resolve_manage_action, situation_priority
    from auto_trade.risk.models import CampaignExposureTarget, ExposureCoordinates
    from auto_trade.risk.joint_allocation import reconcile_exposure_target

    if type(view) is not TradeCampaignView:
        raise ValueError("campaign controller requires TradeCampaignView")

    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                        allow_nan=False).encode()).hexdigest()

    frame_id = "campaign-frame-" + digest((view.trade_campaign_id, view.revision,
        view.decision_revision, view.binding_digest, view.evidence_digest))

    def decision(parent, action, reason, *, quantity=None, cancels=(), hard=None, geometry=None, origin=None,
                 rebalance_bracket=None):
        plan = CampaignActionPlan(trade_campaign_id=view.trade_campaign_id,
            campaign_revision=view.revision, target_decision_revision=view.decision_revision,
            target_binding_digest=view.binding_digest, reason=reason, requested_quantity=quantity,
            cancel_requests=cancels,
            rebalance_bracket_digest=None if rebalance_bracket is None else campaign_rebalance_bracket_digest(rebalance_bracket),
            rebalance_bracket_version=None if rebalance_bracket is None else rebalance_bracket.version,
            planned_add_leg_id=parent.planned_add_leg_id if action is ManageAction.ADD_PARTIAL else None,
            add_origin=parent.add_origin if action is ManageAction.ADD_PARTIAL else None)
        plan_payload = asdict(plan)
        if plan.add_origin is not None:
            plan_payload["add_origin"]["expires_at"] = plan.add_origin.expires_at.isoformat()
        else:
            plan_payload.pop("add_origin")  # preserve pre-origin action identities
        key = digest((frame_id, parent.position_id, parent.position_version, action.value,
                      plan_payload, None if geometry is None else asdict(geometry),
                      None if origin is None else origin.decision_id))
        if hard is not None:
            # Preserve the existing P0/P1 election, route and protection geometry.
            return replace(hard, decision_id="campaign-decision-" + key,
                           idempotency_key="campaign-effect-" + key, campaign_plan=plan)
        if origin is not None:
            return replace(origin, decision_id="campaign-decision-" + key,
                idempotency_key="campaign-effect-" + key, frame_id=frame_id,
                position_version=parent.position_version, action=action,
                required_downstream_route=ACTION_ROUTE[action], proposed_geometry=geometry,
                evidence_refs=origin.evidence_refs + (f"source_decision:{origin.decision_id}",
                    f"desired_source:{parent.desired_demand.request_id}", f"target:{view.binding_digest}"),
                lifecycle_before=parent.lifecycle, lifecycle_after=parent.lifecycle, campaign_plan=plan)
        return ManageDecision(decision_id="campaign-decision-" + key,
            position_id=parent.position_id, frame_id=frame_id, position_version=parent.position_version,
            # This is an allocation target change, not an invented market event.
            situation=Situation.NO_MATERIAL_CHANGE, action=action,
            priority=Priority.P5_PLANNED_ADD if action is ManageAction.ADD_PARTIAL else Priority.P2_FORCED_REDUCE,
            evidence_refs=(f"campaign:{view.trade_campaign_id}", f"target:{view.binding_digest}",
                           f"evidence:{view.evidence_digest}", f"campaign_reason:{reason}"),
            suppressed_situations=(), required_downstream_route=ACTION_ROUTE[action],
            proposed_geometry=geometry, idempotency_key="campaign-effect-" + key,
            policy_version="manage:campaign:v1", lifecycle_before=parent.lifecycle,
            lifecycle_after=parent.lifecycle, campaign_plan=plan)

    def cancel_increases(parent):
        return tuple((order.order_id, "campaign-cancel-" + digest((view.trade_campaign_id,
            parent.position_id, view.decision_revision, view.binding_digest, order.order_id)))
            for order in parent.pending_orders or () if order.kind == "increase"
            and order.remaining_notional_usdt > 0 and not order.cancel_pending)

    hard_actions = []
    hard_triggered = False
    invalidated = view.invalidation is True or view.state is TradeCampaignState.INVALIDATED
    for parent in view.parents:
        facts = tuple(fact for fact in parent.facts
                      if situation_priority(fact.situation) <= Priority.P1_HARD_INVALIDATION)
        if invalidated:
            facts += (SituationFact(Situation.THESIS_DISQUALIFIER_FIRED, view.as_of,
                                   (f"campaign_invalidation:{view.evidence_digest}",)),)
        if view.state is TradeCampaignState.EMERGENCY_EXIT:
            # The input explicitly requests the campaign emergency close; this
            # does not assert liquidation prices or synthesize a hedge.
            facts += (SituationFact(Situation.KILL_EXIT_REQUIRED, view.as_of,
                                   (f"campaign_emergency_exit:{view.evidence_digest}",)),)
        hard_triggered = hard_triggered or bool(facts)
        if not facts or parent.remaining_quantity == 0:
            continue
        hard = resolve_manage_action(parent.position_id, frame_id, parent.position_version, facts,
            lifecycle_before=parent.lifecycle, lifecycle_after=parent.lifecycle,
            p1_full_exit_overrides_protection_debt=True)
        quantity = None
        if hard.action in {ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY}:
            # close_position closes actual inventory. An unfilled reduction is
            # not inventory already removed; Q-R would turn this full-close cap
            # into a partial while the existing approval still correctly uses Q.
            # Existing transactional residual/first-fill checks serialize effects.
            quantity = parent.remaining_quantity
        hard_actions.append(decision(parent, hard.action, "campaign_emergency" if not invalidated
                                     else "campaign_invalidated", quantity=quantity, hard=hard))
    if hard_triggered or invalidated or view.state is TradeCampaignState.EMERGENCY_EXIT:
        # Emergency protection is independent of stale/unknown allocation targets
        # and pending-cancel confirmation. Other increases in the campaign stop.
        for parent in view.parents:
            requests = cancel_increases(parent)
            if requests:
                hard_actions.append(decision(parent, ManageAction.CANCEL_RESTING,
                                             "cancel_campaign_increases", cancels=requests))
        return tuple(sorted(hard_actions, key=lambda item: (
            item.priority, ACTION_RISK_ORDER[item.action], item.position_id, item.decision_id)))

    if type(target) is not CampaignExposureTarget:
        raise ValueError("controller needs an allocated campaign target, not a symbol target")
    if target.campaign_id != view.trade_campaign_id:
        raise ValueError("campaign target identity mismatch")
    for name in ExposureCoordinates.__dataclass_fields__:
        if getattr(target, name) != getattr(view, name):
            raise ValueError(f"campaign target {name} mismatch")
    if not view.parents_complete:
        return ()
    parent_targets = {}
    for row in view.parent_targets:
        if row.campaign_id != view.trade_campaign_id:
            raise ValueError("parent target belongs to another campaign")
        for name in ExposureCoordinates.__dataclass_fields__:
            if getattr(row, name) != getattr(view, name):
                raise ValueError(f"parent target {name} mismatch")
        parent_targets[row.parent_key] = row
    amounts = [row.target_notional_usdt for row in view.parent_targets if row.side is target.side]
    total = None if any(amount is None for amount in amounts) else math.fsum(amounts)
    if (total is None) != (target.target_notional_usdt is None) or (
        total is not None and not math.isclose(total, target.target_notional_usdt, rel_tol=1e-12, abs_tol=1e-12)
    ):
        raise ValueError("parent/campaign target conservation mismatch")

    # A pending cancellation or incomplete physical parent is not free campaign
    # capacity. A different parent's positive target cannot spend that uncertainty.
    # The existing position lattice owns P2/P3 protective geometry. A campaign
    # target must not cancel those exits or replace their demand with an ADD.
    active_desired = {parent.position_id for parent in view.parents
        if parent.desired_demand is not None and parent.desired_demand.status_at(view.as_of) == "active"}
    protected_parents = {parent.position_id for parent in view.parents if any(
        situation_priority(fact.situation) <= Priority.P3_PROFIT_PROTECT for fact in parent.facts)
        and parent.position_id not in active_desired}
    campaign_increase_blocked = bool(protected_parents) or target.target_notional_usdt is None or any(
        parent.remaining_quantity is None or parent.pending_orders is None
        or any(order.cancel_pending and order.remaining_notional_usdt > 0 for order in parent.pending_orders)
        for parent in view.parents)
    actions = []
    for parent in view.parents:
        if parent.side is not target.side:
            continue
        allocated = parent_targets.get(("position", parent.position_id))
        if allocated is None:
            raise ValueError("physical parent target is missing")
        source = parent.desired_demand
        if source is not None:
            if source.status_at(view.as_of) != "active":
                if allocated.target_notional_usdt is not None:
                    raise ValueError("inactive desired source must have an unknown target")
            elif (allocated.target_notional_usdt is not None
                  and parent.remaining_quantity is not None and parent.pending_orders is not None):
                increase = math.fsum(order.remaining_notional_usdt for order in parent.pending_orders
                                    if order.kind == "increase") / view.valuation_price
                expected = min(source.desired_quantity, parent.remaining_quantity + increase) * view.valuation_price
                if not math.isclose(allocated.target_notional_usdt, expected, rel_tol=1e-12, abs_tol=0):
                    raise ValueError("allocated target differs from its original desired source")
        if parent.position_id in protected_parents:
            requests = cancel_increases(parent)
            if requests:
                actions.append(decision(parent, ManageAction.CANCEL_RESTING,
                    "position_protection_priority", cancels=requests))
            continue
        if parent.remaining_quantity is None or parent.pending_orders is None:
            continue
        filled = parent.remaining_quantity * view.valuation_price
        terminal_close = allocated.target_notional_usdt == 0 and not any(
            order.kind == "reduce" and order.remaining_notional_usdt > 0 for order in parent.pending_orders)
        delta = reconcile_exposure_target(allocated, observed=view,
            parent_position_id=parent.position_id, planned_leg_id=None,
            position_version=parent.position_version, side=parent.side,
            filled_notional_usdt=filled, pending_orders=parent.pending_orders,
            rebalance_floor_notional_usdt=0.0 if terminal_close else view.rebalance_floor_notional_usdt)
        already_canceling = {order.order_id for order in parent.pending_orders if order.cancel_pending}
        requests = tuple(pair for pair in delta.cancel_requests if pair[0] not in already_canceling)
        if requests:
            actions.append(decision(parent, ManageAction.CANCEL_RESTING, delta.reason, cancels=requests))
        elif delta.reduce_notional_usdt > 0:
            quantity = parent.remaining_quantity if terminal_close else min(
                parent.remaining_quantity, delta.reduce_notional_usdt / view.valuation_price)
            full = quantity == parent.remaining_quantity
            bracket = None
            if not full:
                bracket = view.rebalance_bracket
                if bracket is None or not bracket.usable(view.as_of, version=bracket.version, symbol=view.symbol):
                    continue
                # Only optional partials use the existing quantity grid. ENTRY/ADD
                # minimums are not reduce-only policy; terminal closes stay exact.
                quantity = bracket.quantize_quantity(quantity)
                if quantity <= 0 or quantity >= parent.remaining_quantity:
                    continue
            origin = parent.desired_decision if parent.position_id in active_desired else None
            geometry = None if full else (
                replace(origin.proposed_geometry, exit_fraction=quantity / parent.remaining_quantity)
                if origin is not None and origin.proposed_geometry is not None
                else ProposedGeometry(exit_fraction=quantity / parent.remaining_quantity))
            actions.append(decision(parent, ManageAction.FULL_EXIT if full else ManageAction.PARTIAL_EXIT,
                delta.reason, quantity=quantity, geometry=geometry, origin=origin, rebalance_bracket=bracket))
        elif delta.increase_notional_usdt > 0:
            can_add = (
                not campaign_increase_blocked
                and view.state in {TradeCampaignState.SCOUT, TradeCampaignState.BUILDING, TradeCampaignState.HARVESTING}
                and view.invalidation is False and parent.remaining_quantity > 0
                and parent.lifecycle is not LifecycleState.CLOSED
                and (view.evidence_digest != view.last_evidence_digest if parent.add_origin is None
                     else view.as_of < parent.add_origin.expires_at)
                and parent.planned_add_leg_id is not None and parent.add_band is not None
                and parent.planned_add_leg_id not in parent.consumed_add_leg_ids
                and all(getattr(view, name) is not None for name in (
                    "initial_budget_cash", "remaining_budget_cash", "active_stop_risk_cash",
                    "pending_risk_cash", "remaining_cost_tail_cash", "margin_available_cash"))
                and view.initial_budget_cash > 0 and view.remaining_budget_cash > 0
                and view.margin_available_cash > 0
            )
            if can_add:
                quantity = delta.increase_notional_usdt / view.valuation_price
                if parent.add_origin is not None:
                    quantity = min(quantity, parent.add_origin.quantity_cap)
                actions.append(decision(parent, ManageAction.ADD_PARTIAL, delta.reason,
                    quantity=quantity,
                    geometry=ProposedGeometry(add_band=parent.add_band)))
    if any(item.action is ManageAction.CANCEL_RESTING for item in actions):
        actions = [item for item in actions if item.action is not ManageAction.ADD_PARTIAL]
    return tuple(sorted(actions, key=lambda item: (
        item.priority, ACTION_RISK_ORDER[item.action], item.position_id, item.decision_id)))


__all__ = [
    "propose_campaign_actions",
    "TRANSITION_ADVANCED",
    "TRANSITION_ILLEGAL_PRIOR_IGNORED",
    "TRANSITION_NO_PRIOR",
    "TRANSITION_UNCHANGED",
    "LifecyclePendingFacts",
    "LifecycleState",
    "LifecycleTransition",
    "classify_lifecycle",
    "classify_lifecycle_transition",
    "illegal_prior_reason",
]
