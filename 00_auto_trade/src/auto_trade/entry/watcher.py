"""Pure scenario-leg watcher with hard invalidation precedence."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from types import MappingProxyType
from typing import Optional

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, LegRuntime, LegState
from auto_trade.entry.models import EntryIntent, TriggerEvidence
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.models import SymbolSnapshot, Timeframe
from auto_trade.observe.quality import FieldQuality
from auto_trade.scenario.models import LegSpec, ScenarioCandidate
from auto_trade.strategy.models import Side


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
        occurred_at=snapshot.captured_at,
    )


def _noop(code: str) -> WatchResult:
    return WatchResult(WatchAction.NOOP, code)


def _defer(code: str) -> WatchResult:
    return WatchResult(WatchAction.DEFER, code)


def _closed_boundary_invalidated(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> bool:
    try:
        timeframe = Timeframe(leg.trigger.timeframe)
    except ValueError:
        raise ValueError("unsupported invalidation timeframe") from None
    closed = tuple(
        candle
        for candle in snapshot.candles.get(timeframe, ())
        if candle.close_time <= snapshot.coherent_watermark
    )
    if not closed:
        raise ValueError("closed invalidation bar unavailable")
    close = closed[-1].close
    if scenario.side is Side.LONG:
        return close < scenario.invalidation.boundary
    return close > scenario.invalidation.boundary


_INVALIDATION_EVALUATORS = MappingProxyType(
    {
        "closed_bar_beyond_boundary": _closed_boundary_invalidated,
        "closed_3m_breaks_rejection_extreme_with_prior_atr_buffer": _closed_boundary_invalidated,
        "closed_15m_breaks_impulse_origin_with_prior_atr_buffer": _closed_boundary_invalidated,
    }
)


def _closed_bar_invalidated(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> bool:
    try:
        evaluator = _INVALIDATION_EVALUATORS[scenario.invalidation.observation_rule]
    except KeyError:
        raise ValueError("unregistered invalidation observation rule") from None
    return evaluator(scenario, leg, snapshot)


def watch_leg(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    runtime: LegRuntime,
    snapshot: SymbolSnapshot,
    evaluators: TriggerEvaluatorRegistry,
) -> WatchResult:
    owned = next((item for item in scenario.legs if item.leg_id == leg.leg_id), None)
    if owned is None or owned != leg:
        raise ValueError("leg is not owned by scenario")
    if runtime.scenario_id != scenario.scenario_id or runtime.leg_id != leg.leg_id:
        raise ValueError("runtime does not belong to scenario leg")
    if snapshot.symbol != scenario.symbol:
        return _defer("snapshot_symbol_mismatch")
    if snapshot.captured_at < scenario.created_at:
        return _defer("snapshot_precedes_scenario")
    if runtime.state not in (LegState.WAITING, LegState.APPROACHING, LegState.ARMED):
        return _noop("leg_not_watchable")
    trigger_reference = leg.trigger.not_before or scenario.created_at
    leg_deadline = min(
        scenario.expires_at,
        trigger_reference + timedelta(seconds=leg.trigger.max_wait_seconds),
    )
    if snapshot.captured_at >= leg_deadline:
        return WatchResult(
            WatchAction.EVENT,
            "scenario_expired",
            _event(runtime, snapshot, EntryEventType.EXPIRED),
        )
    if snapshot.data_health.state is not DataHealthState.HEALTHY:
        return _defer("data_degraded")
    if snapshot.market_conditions.overlays:
        return _defer("market_state_unsupported")

    try:
        invalidated = _closed_bar_invalidated(scenario, leg, snapshot)
    except ValueError:
        return _defer("invalidation_rule_unavailable")
    if invalidated:
        return WatchResult(
            WatchAction.EVENT,
            "scenario_invalidated",
            _event(runtime, snapshot, EntryEventType.INVALIDATED),
        )

    mark_observed = snapshot.fields.get("mark")
    if (
        mark_observed is None
        or mark_observed.meta.quality is not FieldQuality.VALID
        or not isinstance(mark_observed.value, (int, float))
    ):
        return _defer("mark_unavailable")
    mark = float(mark_observed.value)
    try:
        assessment = evaluators.evaluate(leg, scenario.side, snapshot)
    except (KeyError, ValueError):
        return _defer("trigger_unavailable")

    if runtime.state is LegState.WAITING:
        if not assessment.approached:
            return _noop("waiting_for_approach")
        return WatchResult(
            WatchAction.EVENT,
            "leg_approached",
            _event(runtime, snapshot, EntryEventType.APPROACHED),
        )
    if runtime.state is LegState.APPROACHING:
        if not assessment.confirmed:
            return _noop("waiting_for_confirmation")
        return WatchResult(
            WatchAction.EVENT,
            "leg_armed",
            _event(runtime, snapshot, EntryEventType.ARMED),
        )

    if not assessment.confirmed:
        return _defer("confirmation_no_longer_valid")
    evidence = TriggerEvidence(
        frame_id=snapshot.frame_id,
        observed_at=snapshot.captured_at,
        evidence_refs=assessment.evidence_refs,
        facts=assessment.facts,
    )
    decision_id = f"decision-{scenario.scenario_id}-{leg.leg_id}"
    intent = build_entry_intent(
        scenario, leg, evidence, decision_id=decision_id
    )
    return WatchResult(
        WatchAction.INTENT,
        "entry_intent_emitted",
        _event(runtime, snapshot, EntryEventType.INTENT_EMITTED),
        intent,
    )


__all__ = ["WatchAction", "WatchResult", "watch_leg"]
