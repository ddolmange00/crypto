"""Scenario watch tick — store-backed leg advancement with mandatory freshness.

One tick: reap expired scenarios, then for each active (non-expired) scenario/leg run
the pure :func:`watch_leg` verdict and reflect it durably.

  * NOOP / DEFER        → leave the leg row untouched.
  * EVENT               → ``reduce_leg`` then CAS-write the new runtime (a lost CAS is
                          skipped; the frame re-reads next tick — at-least-once safe).
  * INTENT              → same CAS advance, and the emitted :class:`EntryIntent` is
                          collected into the return list (only when the CAS lands).

Freshness triple (``now`` / ``monotonic_now`` / ``mark_freshness_policy``) is a MANDATORY
injection: I-3a moved the entry-lane freshness gate into ``watch_leg`` as all-or-none, and
this tick is the sole caller — there is no code path here that evaluates a leg without the
triple (guarded below), so a stale-but-VALID mark can never silently arm new risk.

Boundary (I-3b): the tick stops at returning the intent list. ``prepare`` / 06 risk / 07
execution are the I-3c order lane — this module never touches them. Re-arm cap release is
also I-3c+ (no ARMED re-entry exists in the current state machine — researcher confirmed).

Handoff durability (I-3c, satisfied): the INTENT_EMITTED leg CAS and the intent outbox
write now land in ONE transaction (``apply_leg_event(..., intent=...)``), so a landed CAS
atomically persists the intent READY and a lost CAS persists nothing. The returned list is
a same-tick convenience mirror; the crash-safe seam for the order lane is the durable
outbox (``read_ready_intents`` / ``mark_consumed`` CAS). Issuing the order itself (prepare/
06 risk/07 execution) remains the I-3c-2 orchestrator's job, not this tick's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Optional, Tuple

from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.lifecycle import reduce_leg
from auto_trade.entry.models import EntryIntent
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.entry.watcher import QUARTER_COOLOFF_SECONDS, WatchAction, watch_leg
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.observe.models import SymbolSnapshot
from auto_trade.observe.quality import FreshnessPolicy
from auto_trade.scenario.models import LegRole


@dataclass(frozen=True)
class WatchTickReport:
    """Structured result of one scenario watch tick.

    ``active_scenarios`` is the total non-expired scenario count read from the store this
    tick — the proliferation gauge. Since setup dedup (04-6, 2026-08-05) a persistent setup
    holds ONE row for its geometry's lifetime (write_candidate REPLAY_NOOP), so steady-state
    growth here now signals genuinely NEW setups/geometries; a runaway climb without matching
    ``reaped`` still surfaces an accumulation defect. ``scenarios_watched`` is
    the subset whose legs were actually evaluated (a snapshot was present); the invariant
    ``scenarios_watched + missing_snapshot == active_scenarios`` holds. ``leg_errors`` carries
    ``(scenario_id, leg_id, error)`` for any leg whose evaluation raised — per-leg isolation
    means that leg is skipped (fail-closed) without aborting the tick.
    """

    scenarios_watched: int
    active_scenarios: int
    legs_evaluated: int
    events_applied: int
    events_conflicted: int
    deferred: int
    noop: int
    reaped: int
    missing_snapshot: int
    intents: Tuple[EntryIntent, ...]
    leg_errors: Tuple[Tuple[str, str, str], ...] = ()
    # 2026-08-04 deep-review: DEFER 를 사유 코드별로 집계 — '쿨오프 때문에 안 들어감'과
    # '셋업 없음'이 사후에 구분되게 한다(추가 필드 — 기존 소비자 무영향).
    defer_codes: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in (
            "scenarios_watched",
            "active_scenarios",
            "legs_evaluated",
            "events_applied",
            "events_conflicted",
            "deferred",
            "noop",
            "reaped",
            "missing_snapshot",
        ):
            if getattr(self, name) < 0:
                raise ValueError("watch tick counts must be non-negative")


def run_scenario_watch_tick(
    store: SqliteScenarioStore,
    snapshots: Mapping[str, SymbolSnapshot],
    trigger_evaluators: TriggerEvaluatorRegistry,
    invalidation_evaluators: InvalidationEvaluatorRegistry,
    *,
    now: datetime,
    monotonic_now: float,
    mark_freshness_policy: FreshnessPolicy,
    protected_scenario_ids: Optional[frozenset[str]] = None,
    quarter_cooloff_seconds: Optional[float] = None,
) -> WatchTickReport:
    # Freshness triple is not optional here (I-3a ownership): refuse to run rather than
    # evaluate any leg without the decision clock + mark policy that watch_leg re-grades
    # against. This is the single guard that forbids an un-injected watch path.
    if now is None or monotonic_now is None or mark_freshness_policy is None:
        raise ValueError(
            "watch tick requires the freshness triple (now, monotonic_now, "
            "mark_freshness_policy) — no un-injected path"
        )
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    # Quarter-boundary cooloff dial (S2a): ``None`` = un-tuned = the consumer's own default, the
    # same "keys/bounds in infra.config, DEFAULT at the consumer" 규약 the risk/manage dials use
    # (bootstrap._risk_limits_from_tuning). Resolved once per tick, not per leg.
    cooloff_seconds = (
        QUARTER_COOLOFF_SECONDS
        if quarter_cooloff_seconds is None
        else float(quarter_cooloff_seconds)
    )

    # A scenario with a live shadow position is protected from the TTL reaper (its SL/TP/
    # invalidation spec is still needed by the exit/manage lanes while the position is open).
    reaped = store.reap_expired(now, protected_scenario_ids=protected_scenario_ids)
    active = store.active_scenarios(now)

    scenarios_watched = 0
    legs_evaluated = 0
    events_applied = 0
    events_conflicted = 0
    deferred = 0
    defer_codes: dict[str, int] = {}
    noop = 0
    missing_snapshot = 0
    intents: list[EntryIntent] = []
    leg_errors: list[Tuple[str, str, str]] = []

    for stored in active:
        snapshot = snapshots.get(stored.candidate.symbol)
        if snapshot is None:
            missing_snapshot += 1
            continue
        scenarios_watched += 1
        legs_by_id = {leg.leg_id: leg for leg in stored.candidate.legs}
        for stored_leg in stored.legs:
            # Per-leg isolation (fail-closed, mirrors scan's per-weapon isolation): one
            # leg's evaluate/reduce/CAS exception must not abort the whole tick — record
            # it and skip only that leg so every other leg still advances.
            try:
                leg_spec = legs_by_id.get(stored_leg.leg_id)
                if leg_spec is None:
                    # A leg row without its owning spec is a corrupt pairing, not a normal
                    # tick outcome; skip it rather than fabricate a spec.
                    continue
                if leg_spec.role is LegRole.ADD:
                    # An ADD-role rung is an 08-managed SECOND ENTRY (manage/adds.py +
                    # app/manage_execution._planned_add_leg), NEVER a 05 entry: arming it here would
                    # emit an EntryIntent and open a phantom ISOLATED position instead of blending
                    # into the parent via the 08 ADD lane. It stays LegState.WAITING (which
                    # _planned_add_leg's _ADD_LEG_REOPEN_STATES allows) so the manage tick surfaces
                    # it. LEG1/LEG2 (plan-time split entries) are unaffected — only ADD is skipped.
                    continue
                legs_evaluated += 1
                result = watch_leg(
                    stored.candidate,
                    leg_spec,
                    stored_leg.runtime,
                    snapshot,
                    trigger_evaluators,
                    invalidation_evaluators,
                    now=now,
                    monotonic_now=monotonic_now,
                    mark_freshness_policy=mark_freshness_policy,
                    quarter_cooloff_seconds=cooloff_seconds,
                )
                if result.action is WatchAction.NOOP:
                    noop += 1
                    continue
                if result.action is WatchAction.DEFER:
                    deferred += 1
                    defer_codes[result.code] = defer_codes.get(result.code, 0) + 1
                    continue

                # Reverse-snapshot guard (second line of defence): watch_leg already
                # defers a snapshot older than the scenario's creation, but a leg that has
                # since advanced carries a later ``last_occurred_at`` — an out-of-order
                # snapshot between the two would regress ``reduce_leg`` (event time cannot
                # regress). Defer here so the reduce is never even reached.
                if snapshot.captured_at < stored_leg.runtime.last_occurred_at:
                    deferred += 1
                    defer_codes["reverse_snapshot"] = defer_codes.get("reverse_snapshot", 0) + 1
                    continue

                # EVENT and INTENT both carry a lifecycle event: reduce then CAS-advance.
                # An INTENT_EMITTED transition also hands its intent to apply_leg_event so
                # the durable outbox row is written in the SAME transaction as the CAS
                # (atomic handoff — see below).
                new_runtime = reduce_leg(stored_leg.runtime, result.event)
                emitted_intent = (
                    result.intent if result.action is WatchAction.INTENT else None
                )
                applied = store.apply_leg_event(
                    stored.candidate.scenario_id,
                    stored_leg.leg_id,
                    new_runtime,
                    expected_revision=stored_leg.runtime.revision,
                    intent=emitted_intent,
                )
                if not applied:
                    events_conflicted += 1
                    continue
                events_applied += 1
                if emitted_intent is not None:
                    # Emitted only on a landed CAS (at-most-once per revision advance) and
                    # already durably persisted READY in the outbox by apply_leg_event; the
                    # returned list mirrors the outbox for the same-tick caller, while the
                    # I-3c order lane consumes it from read_ready_intents (crash-safe) and
                    # is idempotent on intent_id/payload_digest.
                    intents.append(emitted_intent)
            except Exception as exc:
                leg_errors.append(
                    (
                        stored.candidate.scenario_id,
                        stored_leg.leg_id,
                        f"{type(exc).__name__}: {exc}",
                    )
                )

    return WatchTickReport(
        scenarios_watched=scenarios_watched,
        active_scenarios=len(active),
        legs_evaluated=legs_evaluated,
        events_applied=events_applied,
        events_conflicted=events_conflicted,
        deferred=deferred,
        noop=noop,
        reaped=reaped,
        missing_snapshot=missing_snapshot,
        intents=tuple(intents),
        leg_errors=tuple(leg_errors),
        defer_codes=defer_codes,
    )


__all__ = ["WatchTickReport", "run_scenario_watch_tick"]
