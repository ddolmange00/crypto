"""Pure scenario-leg watcher with hard invalidation precedence."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.invalidation import ClosedBarValidation, InvalidationEvaluatorRegistry
from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegRuntime,
    LegState,
    can_publish_setup_terminal,
)
from auto_trade.entry.models import EntryIntent, TriggerEvidence, ValidationCursor
from auto_trade.entry.premise import build_premise_set
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.market_data.health import DataHealthState
from auto_trade.market_data.models import SymbolSnapshot
from auto_trade.market_data.quality import FieldQuality, FreshnessPolicy, assess_quality
from auto_trade.setup.edge import CellKey
from auto_trade.setup.models import LegSpec, ScenarioCandidate


# QUARTER-HOUR BOUNDARY COOLOFF (S2a) — the seconds right after :00/:15/:30/:45 are a crowded,
# adversely-priced execution window (S2a 조사 근거: Shanaev 2023 분기시 효과 t>9 · 7개 거래소 ·
# Kim-Hansen 2026 Binance perp 경계 첫 10초 체결 +26%). An armed leg that would emit its intent
# inside that window is DEFERRED, never skipped: the leg stays ARMED and the next watch tick (5s
# cadence) re-evaluates it, so the entry is delayed past the congestion rather than lost.
#
# The default lives HERE (consumer owns the default value; ``infra/config.py`` owns the key +
# sanity bounds) — the same 규약 as ``manage.*`` / ``risk.*`` dials, so an un-tuned runtime uses
# this number and a dial only overrides it.
QUARTER_COOLOFF_SECONDS = 10.0
ENTRY_QUARTER_COOLOFF_SECONDS_KEY = "entry.quarter_cooloff_seconds"
_QUARTER_MINUTES = 15


class WatchAction(str, Enum):
    NOOP = "noop"
    DEFER = "defer"
    EVENT = "event"
    INTENT = "intent"


@dataclass(frozen=True)
class WatchResult:
    action: WatchAction
    code: str
    event: Optional[EntryEvent] = None
    intent: Optional[EntryIntent] = None
    validation: Optional[ValidationCursor] = None

    def __post_init__(self) -> None:
        if not self.code.strip():
            raise ValueError("watch result code must be non-empty")
        if self.action is WatchAction.INTENT:
            if self.event is None or self.intent is None:
                raise ValueError("INTENT result requires event and intent")
        elif self.intent is not None:
            raise ValueError("only INTENT result may carry an intent")
        if self.action is WatchAction.EVENT and self.event is None:
            raise ValueError("EVENT result requires an event")
        if self.action in (WatchAction.NOOP, WatchAction.DEFER) and self.event is not None:
            raise ValueError("NOOP/DEFER cannot carry an event")


def _event(
    runtime: LegRuntime,
    snapshot: SymbolSnapshot,
    kind: EntryEventType,
    occurred_at: Optional[datetime] = None,
) -> EntryEvent:
    revision = runtime.revision + 1
    raw = "|".join(
        (
            runtime.scenario_id,
            runtime.leg_id,
            str(revision),
            snapshot.frame_id,
            kind.value,
        )
    )
    event_id = f"entry-event-{hashlib.sha256(raw.encode()).hexdigest()[:24]}"
    return EntryEvent(
        event_id=event_id,
        scenario_id=runtime.scenario_id,
        leg_id=runtime.leg_id,
        kind=kind,
        revision=revision,
        occurred_at=occurred_at or snapshot.captured_at,
    )


def _noop(code: str) -> WatchResult:
    return WatchResult(WatchAction.NOOP, code)


def _defer(code: str) -> WatchResult:
    return WatchResult(WatchAction.DEFER, code)


def _seconds_into_quarter(now: datetime) -> float:
    """Elapsed seconds since the last quarter-hour boundary, measured in UTC.

    Normalized to UTC on purpose: the exchange's quarter boundaries are UTC boundaries (klines
    are UTC-aligned), and a zone whose offset is not a multiple of 15 minutes (e.g. +05:45) would
    otherwise put ``minute % 15`` on a different grid than the venue's.
    """
    utc_now = now.astimezone(timezone.utc)
    return (
        (utc_now.minute % _QUARTER_MINUTES) * 60.0
        + utc_now.second
        + utc_now.microsecond / 1_000_000
    )


def watch_leg(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    runtime: LegRuntime,
    snapshot: SymbolSnapshot,
    trigger_evaluators: TriggerEvaluatorRegistry,
    invalidation_evaluators: InvalidationEvaluatorRegistry,
    *,
    now: Optional[datetime] = None,
    monotonic_now: Optional[float] = None,
    mark_freshness_policy: Optional[FreshnessPolicy] = None,
    quarter_cooloff_seconds: float = QUARTER_COOLOFF_SECONDS,
    validation: Optional[ClosedBarValidation] = None,
    validation_unavailable: bool = False,
    decision_clock_unavailable: bool = False,
) -> WatchResult:
    # A non-finite or negative cooloff would silently turn the boundary gate into "never fire"
    # (inf) or "always fire" (negative) — refuse it loudly instead. The operator surface cannot
    # reach here with a bad value (``RuntimeConfig`` rejects anything outside (0, 60]); this
    # guards direct construction, where 0.0 is the DELIBERATE disable seam (bar-aligned harnesses
    # — see the gate below).
    if not math.isfinite(quarter_cooloff_seconds) or quarter_cooloff_seconds < 0.0:
        raise ValueError("quarter_cooloff_seconds must be finite and non-negative")
    # Entry-lane freshness gate (all-or-none, clock is a pure input): when the
    # decision clock and a mark policy are supplied the mark is re-graded against
    # decision time; supplying only part of the triple is a wiring error.
    freshness_inputs = (now, monotonic_now, mark_freshness_policy)
    freshness_gate = any(item is not None for item in freshness_inputs)
    if freshness_gate and any(item is None for item in freshness_inputs):
        raise ValueError(
            "freshness gate requires now, monotonic_now, and mark_freshness_policy together"
        )
    owned = next((item for item in scenario.legs if item.leg_id == leg.leg_id), None)
    if owned is None or owned != leg:
        raise ValueError("leg is not owned by scenario")
    if runtime.scenario_id != scenario.scenario_id or runtime.leg_id != leg.leg_id:
        raise ValueError("runtime does not belong to scenario leg")
    if snapshot.symbol != scenario.symbol:
        return _defer("snapshot_symbol_mismatch")
    if snapshot.captured_at < scenario.created_at:
        return _defer("snapshot_precedes_scenario")
    if not can_publish_setup_terminal(runtime.state):
        return _noop("leg_not_watchable")
    decision_at = snapshot.captured_at
    if validation is not None:
        if validation.cursor.contract_digest != invalidation_evaluators.validation_contract(scenario, leg):
            raise ValueError("validation does not belong to scenario contract")
        decision_at = max(decision_at, validation.cursor.available_at, now or decision_at)
        if decision_at > (now or snapshot.captured_at):
            raise ValueError("validation unavailable at decision time")
    trigger_reference = leg.trigger.not_before or scenario.created_at
    # TWO DISTINCT BOUNDS, deliberately kept separate (2026-07-22):
    #   * ``scenario.expires_at`` — the SETUP's lifetime. Now normally ``None``: a thesis dies when
    #     PRICE breaks its premise (invalidation), not on a clock (대표님 "수명을 없애").
    #   * ``trigger.max_wait_seconds`` — how long THIS leg waits for its entry trigger to fire. A
    #     per-leg waiting bound, not a claim that the setup is dead.
    # When the setup has no clock lifetime, only the leg's own wait bounds the watch.
    leg_deadline = trigger_reference + timedelta(seconds=leg.trigger.max_wait_seconds)
    if scenario.expires_at is not None:
        leg_deadline = min(scenario.expires_at, leg_deadline)
    # ``max_wait_seconds`` bounds trigger production only. Once an intent exists, its own
    # durable TTL / passive deadline owns expiry; reusing the trigger deadline here can cancel
    # an already-approved or resting order even though its execution contract is still live.
    triggerable = runtime.state in (
        LegState.WAITING,
        LegState.APPROACHING,
        LegState.ARMED,
    )
    expired = triggerable and decision_at >= leg_deadline
    # DATA-QUALITY / ENTRY-SAFETY BOUNDARY (대표님 2026-07-21) — the same split 04 uses
    # (scenario/materializer.py), so the two lanes cannot drift apart.
    #
    # This gate used to DEFER on anything not HEALTHY, which also caught PARTIAL. PARTIAL means
    # ONLY that an OPTIONAL, non-required field is missing or stale: observe/health.py:111-116
    # raises UNUSABLE exclusively on ``required_failure`` and lands everything else in PARTIAL.
    # The entry decision below reads exactly TWO inputs — the ``mark`` field and the candle
    # series (entry/trigger.py:73,82,114,137,146 and entry/invalidation.py:63 read nothing
    # else) — and both already carry STRICTER, per-input gates than this snapshot-wide flag:
    #   * mark      — must be present and FieldQuality.VALID (below), and when the freshness
    #                 triple is injected it is re-graded against the decision clock, so an aged
    #                 or clock-inconsistent mark defers regardless of snapshot health.
    #   * candles   — truncated to the coherent watermark by observe/builder.py, and cadence /
    #                 gap contracts are enforced by strategy/requirements.py upstream.
    # So an optional field the entry lane never reads cannot make an entry unsafe; deferring on
    # it only starved the intent ledger.
    #
    # UNUSABLE stays fail-closed, and it is the correct no-lookahead boundary rather than a
    # convention: observe/builder.py:86-114 FORCES UNUSABLE on any temporal-integrity violation
    # (a field whose event_time is beyond the future-skew tolerance, or an uncontracted field
    # with unknown event_time). Lookahead therefore cannot pass this gate.
    if snapshot.data_health.state is DataHealthState.UNUSABLE and expired:
        return WatchResult(
            WatchAction.EVENT,
            "scenario_expired",
            _event(runtime, snapshot, EntryEventType.EXPIRED, decision_at),
        )
    if snapshot.data_health.state is DataHealthState.UNUSABLE:
        return _defer("data_unusable")
    # OVERLAY POLICY IS A STRATEGY DECLARATION, NOT AN ENTRY-LANE VETO (대표님 2026-07-21).
    # A blanket ``if overlays: defer`` here was a duplicate of a check that belongs — and now
    # lives — where the owning strategy is actually in hand:
    #   * 03 detector — each weapon declares its own ``_BLOCKED_OVERLAYS`` and abstains, so no
    #                   opinion (hence no scenario, hence no leg) is ever born under an overlay
    #                   the strategy cannot trade.
    #   * 04 blueprint — scenario/materializer._unsupported_overlays admits a scenario only for
    #                   the overlays the blueprint declared via ``allowed_overlays``.
    # This lane holds a ScenarioCandidate, not its blueprint, so it can only re-apply the veto
    # BLANKET — which would silence exactly the weapons whose thesis IS that regime (a
    # funding-dislocation fade can never fire while DERIVATIVE_DISLOCATION is on) and make the
    # 04 declaration unreachable. Removing the duplicate keeps one owner per decision.
    #
    # CLOSED BY U3 (2026-09-13) — the residual this comment used to record ("an overlay that
    # switches ON after materialization is no longer re-checked for a strategy that did not
    # declare it") is now covered by the PERSISTENT premise axis: the intent emitted below
    # carries the gating-overlay SET and the primary regime observed at this instant, and the
    # order lane refuses it at every later stage if a gating overlay appeared (or the regime
    # flipped) since. That is NOT the blanket veto this lane correctly refuses — a strategy
    # whose thesis IS an overlay was triggered inside it, so that overlay is part of its own
    # premise and can never breach it. See ``entry/premise``.

    try:
        if validation_unavailable:
            raise ValueError("closed invalidation history unavailable")
        if validation is None:
            invalidated = invalidation_evaluators.evaluate_since_creation(scenario, leg, snapshot)
        else:
            invalidated = validation.invalidated_at is not None
            if not invalidated and validation.missing_range is not None:
                raise ValueError("closed invalidation history incomplete")
    except ValueError:
        # Data insufficiency (no mark / no candles / bad cadence) — a legitimate, quiet defer.
        if expired:
            return WatchResult(
                WatchAction.EVENT,
                "scenario_expired",
                _event(runtime, snapshot, EntryEventType.EXPIRED, decision_at),
            )
        return _defer(
            "decision_clock_unavailable" if decision_clock_unavailable else
            "invalidation_history_incomplete" if validation is not None and validation.missing_range
            else "invalidation_rule_unavailable"
        )
    # A KeyError (unregistered rule) is DELIBERATELY not caught (E3b 협소화, 2026-08-01): a
    # registry gap is a configuration error that boot invariant ⑧ already fails closed on, and
    # letting it hide inside a quiet defer is exactly how 5/8 blueprints once died silently as
    # "market quiet" (quant S2-3). If it ever fires at runtime, it must crash loudly.
    if invalidated:
        return WatchResult(
            WatchAction.EVENT,
            "scenario_invalidated",
            _event(runtime, snapshot, EntryEventType.INVALIDATED, decision_at),
        )
    if expired:
        return WatchResult(
            WatchAction.EVENT,
            "scenario_expired",
            _event(runtime, snapshot, EntryEventType.EXPIRED, decision_at),
        )

    # Setup invalidation/expiry stays observable after intent emission, but no later state may
    # approach, arm, or emit another intent. This gate intentionally sits AFTER both terminal
    # producers; placing it above them was the E4b producer-loss root cause.
    if not triggerable:
        return _noop("leg_not_triggerable")
    if decision_clock_unavailable:
        # Previously known terminal facts above remain publishable. Only a new
        # trigger needs a current clock with which to grade mark freshness.
        return _defer("decision_clock_unavailable")

    if (
        leg.trigger.not_before is not None
        and snapshot.captured_at < leg.trigger.not_before
    ):
        return _defer("trigger_not_before_pending")

    mark_observed = snapshot.fields.get("mark")
    if (
        mark_observed is None
        or mark_observed.meta.quality is not FieldQuality.VALID
        or not isinstance(mark_observed.value, (int, float))
    ):
        return _defer("mark_unavailable")
    if freshness_gate:
        # The mark was VALID when captured; re-grade it against the decision-time
        # clock so a mark that has since aged past its freshness bound cannot arm
        # new risk. A re-grade that cannot run fails closed (defer, never proceed).
        try:
            effective_quality = assess_quality(
                mark_observed,
                mark_freshness_policy,
                now=now,
                monotonic_now=monotonic_now,
            )
        except (ValueError, TypeError):
            return _defer("mark_freshness_unavailable")
        if effective_quality is not FieldQuality.VALID:
            # De-mask the re-grade cause: a mark that merely aged (STALE) is a
            # different failure than one that is arithmetically unusable or arrived
            # before it was sent (INVALID: non-finite value / clock regression /
            # future skew) or lacks an event_time (UNKNOWN_TIME). Report the true
            # cause (mark_<quality>) instead of collapsing everything to "mark_stale",
            # which would hide clock/skew faults behind a benign staleness label.
            return _defer(f"mark_{effective_quality.value}")
    try:
        assessment = trigger_evaluators.evaluate(leg, scenario.side, snapshot)
    except ValueError:
        # Data insufficiency only — an unregistered evaluator (KeyError) propagates loudly
        # (boot invariant ⑤ makes it unreachable; see the invalidation-side note above).
        return _defer("trigger_unavailable")

    if runtime.state is LegState.WAITING:
        if not assessment.approached:
            return _noop("waiting_for_approach")
        return WatchResult(
            WatchAction.EVENT,
            "leg_approached",
            _event(runtime, snapshot, EntryEventType.APPROACHED, decision_at),
        )
    if runtime.state is LegState.APPROACHING:
        if not assessment.confirmed:
            return _noop("waiting_for_confirmation")
        return WatchResult(
            WatchAction.EVENT,
            "leg_armed",
            _event(runtime, snapshot, EntryEventType.ARMED, decision_at),
        )

    if not assessment.confirmed:
        return _defer("confirmation_no_longer_valid")
    # QUARTER-HOUR BOUNDARY COOLOFF (S2a). Placed HERE — after the confirmation holds, before the
    # intent is built — so it delays only the risk-INCREASING emission; approach/arm transitions
    # and every invalidation/expiry path above are untouched, and the leg simply stays ARMED for
    # the next tick (DEFER, not skip: no event, no state write, no lost setup).
    #
    # The clock is the DECISION clock (``now``, injected by app/watch.py:158 from the exchange
    # clock at 5s watch cadence) — never ``snapshot.captured_at``, whose 30s scan frame has no
    # resolution to tell "3s past the boundary" from "40s past it".
    #
    # DEADLINE INTERPLAY (2026-08-04 codex REFUTE 판정 = 의도): a leg whose ``max_wait``
    # deadline falls INSIDE the cooloff window loses its shot (next evaluation sees it expired).
    # That is not a defect — an entry that can ONLY exist in the boundary's first seconds is
    # exactly the adversely-priced fill this gate exists to skip; the deadline itself is never
    # moved (no acceleration, no extension — extension would fork replay determinism).
    #
    # SCOPE (2026-08-04 deep-review): this gates intent EMISSION only — an intent emitted just
    # BEFORE the boundary still executes inside the window on the entry tick, and the ADD lane
    # has no boundary gate at all. Widening either is a separate, evidence-gated decision.
    #
    # ``now is None`` = no clock injected = the pure-function test/analysis path; production has
    # no such path (``run_scenario_watch_tick`` refuses to run without the freshness triple,
    # app/watch.py:102-106). ``quarter_cooloff_seconds == 0.0`` disables the gate for bar-aligned
    # harnesses whose decision clock sits ON the boundary by construction (the same explicit-
    # disable seam the S1 invalidation-decisiveness dial documents in infra/config.py).
    if (
        now is not None
        and quarter_cooloff_seconds > 0.0
        and _seconds_into_quarter(now) < quarter_cooloff_seconds
    ):
        return _defer("quarter_boundary_cooloff")
    evidence = TriggerEvidence(
        frame_id=snapshot.frame_id,
        observed_at=decision_at,
        evidence_refs=assessment.evidence_refs,
        facts={
            **assessment.facts,
            "trigger_event": leg.trigger.event,
            "trigger_confirmation": leg.trigger.confirmation,
            "trigger_timeframe": leg.trigger.timeframe,
            **({
                "validation_contract_digest": validation.cursor.contract_digest,
                "validation_evaluated_through": validation.cursor.evaluated_through.isoformat(),
                "validation_available_at": validation.cursor.available_at.isoformat(),
            } if validation is not None else {}),
        },
        # 트리거가 선언한 확정 위치를 intent 로 관통시킨다 — 진입 레인은 evaluator 를 다시
        # 부를 수 없으므로(그 순간의 스냅샷이 없다) 이 사실은 여기서만 실릴 수 있다.
        confirmed_beyond_band=assessment.confirmed_beyond_band,
    )
    # Include the arming revision (matches the INTENT_EMITTED event revision below)
    # so a re-armed leg derives a distinct intent_id instead of colliding a fresh
    # payload_digest onto a reused intent_id (I-3b CAS integrity).
    revision = runtime.revision + 1
    decision_id = f"decision-{scenario.scenario_id}-{leg.leg_id}-{revision}"
    intent = build_entry_intent(
        scenario,
        leg,
        evidence,
        decision_id=decision_id,
        cell_key=CellKey(
            strategy_id=scenario.strategy_id,
            regime=snapshot.market_conditions.primary_regime.value,
            side=scenario.side,
            style=scenario.style,
        ),
        # U3: bind the three premises to THIS decision instant. ``decision_at`` (not
        # ``snapshot.captured_at``) is the knowledge clock every other fact on this intent is
        # stamped with, so ``validated_through`` cannot claim an earlier proof than the
        # evidence it rode.
        premise=build_premise_set(
            scenario,
            leg,
            snapshot.market_conditions,
            confirmed_beyond_band=assessment.confirmed_beyond_band,
            validation_contract_digest=(
                None if validation is None else validation.cursor.contract_digest
            ),
            validated_through=decision_at,
        ),
    )
    return WatchResult(
        WatchAction.INTENT,
        "entry_intent_emitted",
        _event(runtime, snapshot, EntryEventType.INTENT_EMITTED, decision_at),
        intent,
    )


__all__ = [
    "ENTRY_QUARTER_COOLOFF_SECONDS_KEY",
    "QUARTER_COOLOFF_SECONDS",
    "WatchAction",
    "WatchResult",
    "watch_leg",
]
