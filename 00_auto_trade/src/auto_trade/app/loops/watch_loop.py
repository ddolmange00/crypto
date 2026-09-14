"""Scenario watch tick — store-backed leg advancement with mandatory freshness.

One tick: reap expired scenarios, then for each active (non-expired) scenario/leg run
the pure :func:`watch_leg` verdict and reflect it durably.

  * NOOP / DEFER        → preserve lifecycle; persist contiguous validation progress.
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

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable, Mapping, Optional, Protocol, Tuple

from auto_trade.app.opportunity_gate import (
    DEFER_ARBITER,
    DEFER_GATE_ERROR,
    AdmissionReport,
    PendingEntryIntent,
)
from auto_trade.entry.invalidation import ClosedBarValidation, InvalidationEvaluatorRegistry
from auto_trade.entry.lifecycle import (
    EntryEvent, EntryEventType, LegState, can_publish_setup_terminal, reduce_leg,
)
from auto_trade.entry.models import EntryIntent
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.entry.watcher import QUARTER_COOLOFF_SECONDS, WatchAction, watch_leg
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.research.learn.watch_disposition import (
    STAGE_EVENT,
    STAGE_GATE,
    STAGE_NOOP,
    STAGE_WATCH,
    LegDisposition,
)
from auto_trade.market_data.health import DataHealthState
from auto_trade.market_data.models import CandleBar, SymbolSnapshot, Timeframe, timeframe_seconds
from auto_trade.market_data.quality import FreshnessPolicy
from auto_trade.setup.models import LegRole


class ClosedCandleSource(Protocol):
    def closed_candles(
        self, symbol: str, timeframe: Timeframe, start_open: datetime, end_open: datetime,
    ) -> tuple[CandleBar, ...]: ...


# Same bounded public-range unit as the protective backfill. This is I/O work
# sizing, not a trading cooldown or a second operating mode.
_MAX_VALIDATION_BACKFILL_BARS = 1000


def _validate_history(
    registry, scenario, leg, snapshot, cursor, *, source, decision_clock,
    now, monotonic_now, cache,
) -> tuple[ClosedBarValidation, datetime, float]:
    """Restore one missing chunk outside SQLite, then evaluate at its knowledge clock."""
    tf = Timeframe(leg.trigger.timeframe)
    bars = tuple(snapshot.candles.get(tf, ()))
    available = max(snapshot.captured_at, cursor.available_at if cursor is not None else snapshot.captured_at)
    if available > now or snapshot.coherent_watermark > now:
        raise ValueError("invalidation evidence unavailable at decision time")
    assessment = registry.validate_closed_history(
        scenario, leg, snapshot, bars=bars, cursor=cursor, available_at=available,
    )
    if assessment.invalidated_at is not None or assessment.missing_range is None or source is None:
        return assessment, now, monotonic_now
    if decision_clock is None:
        raise ValueError("candle recovery requires the injected decision clock")
    start, stop = assessment.missing_range
    stop = min(stop, start + timedelta(seconds=timeframe_seconds(tf) * _MAX_VALIDATION_BACKFILL_BARS))
    key = (scenario.symbol, tf, start, stop)
    if key not in cache:
        try:
            recovered = tuple(source.closed_candles(*key))
            failure = None
        except Exception as exc:  # public range failure leaves a named missing interval
            recovered, failure = (), exc
        received_now, received_monotonic = decision_clock()
        if received_now < now or received_monotonic < monotonic_now:
            raise ValueError("candle recovery clock moved backwards")
        cache[key] = (recovered, received_now, received_monotonic, failure)
    recovered, received_now, received_monotonic, failure = cache[key]
    now, monotonic_now = max(now, received_now), max(monotonic_now, received_monotonic)
    if failure is not None:
        return assessment, now, monotonic_now
    if any(bar.open_time < start or bar.close_time > stop for bar in recovered):
        raise ValueError("recovered candle lies outside requested closed interval")
    # Do not augment the trigger snapshot or retain derived facts on this history.
    # Only the declared candle-local invalidation evaluator sees these rows.
    assessment = registry.validate_closed_history(
        scenario, leg, snapshot, bars=bars + recovered, cursor=cursor,
        available_at=max(available, received_now),
    )
    return assessment, now, monotonic_now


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
    # 2026-09-06: the same DEFERs per LEG (scenario, leg, symbol, strategy, side, stage, code) so
    # the tick owner can persist them (``learn/watch_disposition``). ``defer_codes`` alone could
    # not say WHICH candidate the opportunity gate held — the only armed leg of the book sat in
    # ``market_view:not_selected`` for 3.5h with zero log lines and zero ledger rows (E-5 class).
    # (That code no longer exists — S07 replaced the membership rule with ``allocation:*`` verdicts;
    # the incident is kept verbatim because it is WHY this per-leg plane exists.)
    leg_dispositions: Tuple[LegDisposition, ...] = ()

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


def _leg_disposition(stored, stored_leg, stage: str, code: str) -> LegDisposition:
    """The census unit for one held leg — identity from the stored candidate, never re-derived."""
    candidate = stored.candidate
    side = candidate.side
    return LegDisposition(
        scenario_id=candidate.scenario_id,
        leg_id=stored_leg.leg_id,
        symbol=candidate.symbol,
        strategy_id=candidate.strategy_id,
        side=side.value if hasattr(side, "value") else str(side),
        stage=stage,
        code=code,
    )


def run_scenario_watch_tick(
    store: SqliteScenarioStore,
    snapshots: Mapping[str, SymbolSnapshot],
    trigger_evaluators: TriggerEvaluatorRegistry,
    invalidation_evaluators: InvalidationEvaluatorRegistry,
    *,
    now: datetime,
    monotonic_now: float,
    mark_freshness_policy: FreshnessPolicy,
    opportunity_gate,
    protected_scenario_ids: Optional[frozenset[str]] = None,
    quarter_cooloff_seconds: Optional[float] = None,
    closed_candle_source: Optional[ClosedCandleSource] = None,
    decision_clock: Optional[Callable[[], tuple[datetime, float]]] = None,
) -> WatchTickReport:
    # Freshness triple is not optional here (I-3a ownership): refuse to run rather than
    # evaluate any leg without the decision clock + mark policy that watch_leg re-grades
    # against. This is the single guard that forbids an un-injected watch path.
    if now is None or monotonic_now is None or mark_freshness_policy is None:
        raise ValueError(
            "watch tick requires the freshness triple (now, monotonic_now, "
            "mark_freshness_policy) — no un-injected path"
        )
    # Two-phase watch (04-6 Phase 2, 2026-08-05): the gate is REQUIRED, not defaulted —
    # a production wiring that forgets arbitration must fail loudly here, never silently
    # publish un-arbitrated intents. Unit scopes that exercise watch mechanics only pass
    # ``AdmitAllGate()`` explicitly (that choice is then visible at the call site).
    if opportunity_gate is None or not callable(
        getattr(opportunity_gate, "admit", None)
    ):
        raise ValueError(
            "watch tick requires an opportunity gate with an admit() port — "
            "pass ArbiterOpportunityGate (production) or AdmitAllGate (unit scope)"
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
    history_cache = {}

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
    # Phase-1 holds INTENT verdicts here (runtime untouched); phase-2 commits only what
    # the opportunity gate admits. Non-INTENT lifecycle EVENTs (approach/invalidation/
    # expiry) are facts, not opportunities — they CAS immediately as before.
    pending_commits: list[tuple] = []  # (stored, stored_leg, result)
    leg_dispositions: list[LegDisposition] = []

    # Complete blocking recovery BEFORE evaluating any trigger. Otherwise a later
    # symbol's GET can age an already-pending intent or the next symbol's mark.
    validations = {}
    validation_failures = {}
    history_clock_used = False

    def refresh_history_clock():
        nonlocal now, monotonic_now, history_clock_used
        history_clock_used = True
        next_now, next_monotonic = decision_clock()
        if (
            not isinstance(next_now, datetime) or next_now.tzinfo is None
            or not math.isfinite(next_monotonic)
            or next_now < now or next_monotonic < monotonic_now
        ):
            raise ValueError("candle recovery clock moved backwards or is invalid")
        # Retain a valid pair even if range/cadence validation raises AFTER I/O.
        now, monotonic_now = next_now, next_monotonic
        return now, monotonic_now

    for stored in active:
        candidate = stored.candidate
        snapshot = snapshots.get(candidate.symbol)
        if (snapshot is None or snapshot.symbol != candidate.symbol
            or snapshot.captured_at < candidate.created_at
            or snapshot.data_health.state is DataHealthState.UNUSABLE):
            continue
        specs = {leg.leg_id: leg for leg in candidate.legs}
        for stored_leg in stored.legs:
            spec = specs.get(stored_leg.leg_id)
            if (spec is None or spec.role is LegRole.ADD
                or not can_publish_setup_terminal(stored_leg.runtime.state)):
                continue
            key = (candidate.scenario_id, spec.leg_id)
            try:
                if invalidation_evaluators.validation_contract(candidate, spec) is None:
                    continue
                validations[key], now, monotonic_now = _validate_history(
                    invalidation_evaluators, candidate, spec, snapshot, stored_leg.validation,
                    source=closed_candle_source,
                    decision_clock=refresh_history_clock if decision_clock is not None else None,
                    now=now, monotonic_now=monotonic_now, cache=history_cache,
                )
            except Exception as exc:
                validation_failures[key] = exc
    clock_unavailable = False
    if history_clock_used:
        try:
            refresh_history_clock()
        except Exception:
            # A missing/invalid decision clock cannot grade freshness. The next
            # tick retries through the existing data-validity contract.
            clock_unavailable = True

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
                if stored_leg.runtime.state in (
                    LegState.WAITING, LegState.APPROACHING, LegState.ARMED
                ):
                    declaration_reason = store.read_entry_declaration_denial(
                        stored.candidate.scenario_id, decision_as_of=now
                    )
                    if declaration_reason is not None:
                        if (declaration_reason != "intent_semantic_stale"
                                or now < stored_leg.runtime.last_occurred_at):
                            deferred += 1
                            defer_codes[declaration_reason] = defer_codes.get(declaration_reason, 0) + 1
                            leg_dispositions.append(_leg_disposition(
                                stored, stored_leg, STAGE_WATCH, declaration_reason
                            ))
                            continue
                        revision = stored_leg.revision + 1
                        event = EntryEvent(
                            event_id=f"declaration-withdrawn:{stored.candidate.scenario_id}:{stored_leg.leg_id}:{revision}",
                            scenario_id=stored.candidate.scenario_id,
                            leg_id=stored_leg.leg_id, kind=EntryEventType.RISK_DENIED,
                            revision=revision, occurred_at=now,
                        )
                        if store.apply_leg_event(
                            stored.candidate.scenario_id, stored_leg.leg_id,
                            reduce_leg(stored_leg.runtime, event),
                            expected_revision=stored_leg.revision,
                        ):
                            events_applied += 1
                            leg_dispositions.append(_leg_disposition(
                                stored, stored_leg, STAGE_EVENT, declaration_reason
                            ))
                        else:
                            events_conflicted += 1
                        continue
                key = (stored.candidate.scenario_id, stored_leg.leg_id)
                validation = validations.get(key)
                failure = validation_failures.get(key)
                if failure is not None and not isinstance(failure, ValueError):
                    raise failure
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
                    validation=validation,
                    validation_unavailable=failure is not None,
                    decision_clock_unavailable=clock_unavailable,
                )
                if validation is not None:
                    result = replace(result, validation=validation.cursor)
                if (result.action in (WatchAction.NOOP, WatchAction.DEFER)
                    and result.validation is not None and result.validation != stored_leg.validation):
                    if not store.apply_leg_validation(
                        stored.candidate.scenario_id, stored_leg.leg_id, result.validation,
                        expected_revision=stored_leg.runtime.revision,
                        expected_validation=stored_leg.validation,
                    ):
                        events_conflicted += 1
                        continue
                if result.action is WatchAction.NOOP:
                    noop += 1
                    # Alive-but-not-at-band is a funnel state too (a leg that never approaches
                    # would otherwise leave no durable trace between "materialized" and "reaped").
                    leg_dispositions.append(
                        _leg_disposition(stored, stored_leg, STAGE_NOOP, result.code)
                    )
                    continue
                if result.action is WatchAction.DEFER:
                    deferred += 1
                    defer_codes[result.code] = defer_codes.get(result.code, 0) + 1
                    leg_dispositions.append(_leg_disposition(stored, stored_leg, STAGE_WATCH, result.code))
                    continue

                # Reverse-snapshot guard (second line of defence): watch_leg already
                # defers a snapshot older than the scenario's creation, but a leg that has
                # since advanced carries a later ``last_occurred_at`` — an out-of-order
                # snapshot between the two would regress ``reduce_leg`` (event time cannot
                # regress). Defer here so the reduce is never even reached.
                if result.event.occurred_at < stored_leg.runtime.last_occurred_at:
                    deferred += 1
                    defer_codes["reverse_snapshot"] = defer_codes.get("reverse_snapshot", 0) + 1
                    leg_dispositions.append(
                        _leg_disposition(stored, stored_leg, STAGE_WATCH, "reverse_snapshot")
                    )
                    continue

                if result.action is WatchAction.INTENT:
                    # Phase-1 HOLD (two-phase watch): an INTENT verdict is an OPPORTUNITY,
                    # not yet a commitment — batch it for arbitration. The leg runtime is
                    # untouched, so a non-admitted opportunity is re-evaluated (and
                    # re-arbitrated against fresh economics) next tick.
                    pending_commits.append((stored, stored_leg, result))
                    continue

                # Non-INTENT EVENT: a lifecycle fact (approach/invalidation/expiry) —
                # reduce then CAS-advance immediately, exactly as before.
                new_runtime = reduce_leg(stored_leg.runtime, result.event)
                applied = store.apply_leg_event(
                    stored.candidate.scenario_id,
                    stored_leg.leg_id,
                    new_runtime,
                    expected_revision=stored_leg.runtime.revision,
                    **({"validation": result.validation, "expected_validation": stored_leg.validation}
                       if result.validation is not None else {}),
                )
                if not applied:
                    events_conflicted += 1
                    continue
                events_applied += 1
                # Lifecycle facts are otherwise REAPED with the scenario row (no ledger) — the
                # census is the only durable trace of "how many materialized legs ever armed".
                leg_dispositions.append(_leg_disposition(stored, stored_leg, STAGE_EVENT, result.code))
            except Exception as exc:
                leg_errors.append(
                    (
                        stored.candidate.scenario_id,
                        stored_leg.leg_id,
                        f"{type(exc).__name__}: {exc}",
                    )
                )

    # ── Phase 2: arbitrate the batch, commit only the admitted ──
    # COMMIT CONTRACT (grok S2 doc-lock, 2026-08-05): the admitted set is NOT one atomic
    # multi-intent transaction — each admitted leg commits per-leg (reduce+CAS+outbox in
    # ITS one transaction), mirroring the tick's per-leg isolation everywhere else. A
    # mid-batch fault therefore leaves the earlier commits durable and the later legs
    # untouched (they re-fire and re-arbitrate next tick) — fail-closed in the only
    # direction that matters (never over-publishes), surfaced through leg_errors.
    if pending_commits:
        pending_items = [
            PendingEntryIntent(
                scenario_id=stored.candidate.scenario_id,
                leg_id=stored_leg.leg_id,
                intent=result.intent,
            )
            for stored, stored_leg, result in pending_commits
        ]
        try:
            admission = opportunity_gate.admit(pending_items, now=now)
        except Exception as exc:  # noqa: BLE001 — gate fault: publish 0, fail-closed
            admission = AdmissionReport(
                admitted=frozenset(),
                deferred={item.key: DEFER_GATE_ERROR for item in pending_items},
            )
            leg_errors.append(("<gate>", "<batch>", f"{type(exc).__name__}: {exc}"))
        for stored, stored_leg, result in pending_commits:
            key = (stored.candidate.scenario_id, stored_leg.leg_id)
            if key not in admission.admitted:
                try:
                    if result.validation is not None and result.validation != stored_leg.validation:
                        if not store.apply_leg_validation(
                            stored.candidate.scenario_id, stored_leg.leg_id, result.validation,
                            expected_revision=stored_leg.runtime.revision,
                            expected_validation=stored_leg.validation,
                        ):
                            events_conflicted += 1
                            continue
                except Exception as exc:
                    leg_errors.append((key[0], key[1], f"{type(exc).__name__}: {exc}"))
                    continue
                deferred += 1
                code = admission.deferred.get(key, DEFER_ARBITER)
                defer_codes[code] = defer_codes.get(code, 0) + 1
                leg_dispositions.append(_leg_disposition(stored, stored_leg, STAGE_GATE, code))
                continue
            try:
                # Reduce + CAS + durable READY outbox in ONE transaction (atomic handoff —
                # unchanged contract; only WHO reaches this point changed).
                new_runtime = reduce_leg(stored_leg.runtime, result.event)
                applied = store.apply_leg_event(
                    stored.candidate.scenario_id,
                    stored_leg.leg_id,
                    new_runtime,
                    expected_revision=stored_leg.runtime.revision,
                    intent=result.intent,
                    # S07 (R4 §2-c): the allocation THIS candidate was admitted under, durable in
                    # the same transaction as the CAS — the entry lane reads it back to bound 06's
                    # sizing and to re-check a partial fill. A process-wide "latest allocation"
                    # would hand that lane a solve this candidate was never in (S07 검수, Codex ②).
                    allocation=admission.allocations.get(key),
                    **({"validation": result.validation, "expected_validation": stored_leg.validation}
                       if result.validation is not None else {}),
                )
                if not applied:
                    events_conflicted += 1
                    continue
                events_applied += 1
                leg_dispositions.append(_leg_disposition(stored, stored_leg, STAGE_EVENT, "intent_emitted"))
                # Emitted only on a landed CAS (at-most-once per revision advance) and
                # already durably persisted READY in the outbox by apply_leg_event; the
                # returned list mirrors the outbox for the same-tick caller, while the
                # I-3c order lane consumes it from read_ready_intents (crash-safe) and
                # is idempotent on intent_id/payload_digest.
                intents.append(result.intent)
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
        leg_dispositions=tuple(leg_dispositions),
    )


__all__ = ["WatchTickReport", "run_scenario_watch_tick"]

