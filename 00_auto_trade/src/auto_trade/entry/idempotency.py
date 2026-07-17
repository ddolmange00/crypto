"""Deterministic entry-intent identity and canonical payload hashing."""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields, is_dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Any

from auto_trade.entry.models import EntryIntent, TriggerEvidence
from auto_trade.scenario.models import LegSpec, ScenarioCandidate


def _canonical(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, MappingProxyType):
        value = dict(value)
    if is_dataclass(value):
        return {
            item.name: _canonical(getattr(value, item.name))
            for item in fields(value)
        }
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in sorted(value.items(), key=lambda x: str(x[0]))}
    if isinstance(value, (tuple, list)):
        return [_canonical(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_canonical(item) for item in value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"unsupported intent payload value: {type(value).__name__}")


def _digest(payload: dict) -> str:
    encoded = json.dumps(
        _canonical(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def build_entry_intent(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    evidence: TriggerEvidence,
    *,
    decision_id: str,
) -> EntryIntent:
    owned = next((item for item in scenario.legs if item.leg_id == leg.leg_id), None)
    if owned is None or owned != leg:
        raise ValueError("leg is not owned by scenario")
    logical_key = {
        "scenario_id": scenario.scenario_id,
        "leg_id": leg.leg_id,
        "decision_id": decision_id,
    }
    intent_id = f"entry-{_digest(logical_key)[:24]}"
    payload = {
        **logical_key,
        "scenario_digest": scenario.input_digest,
        "blueprint_id": scenario.blueprint_id,
        "blueprint_version": scenario.blueprint_version,
        "scenario_frame_id": scenario.frame_id,
        "style": scenario.style,
        "trigger_evidence": evidence,
        "entry_band": leg.band,
        "allocation_frac": leg.allocation_frac,
        "invalidation": scenario.invalidation,
        "payoff": scenario.payoff,
    }
    return EntryIntent(
        intent_id=intent_id,
        payload_digest=_digest(payload),
        decision_id=decision_id,
        scenario_id=scenario.scenario_id,
        thesis_id=scenario.thesis_plan.thesis_id,
        strategy_id=scenario.strategy_id,
        blueprint_id=scenario.blueprint_id,
        blueprint_version=scenario.blueprint_version,
        scenario_frame_id=scenario.frame_id,
        frame_id=evidence.frame_id,
        symbol=scenario.symbol,
        side=scenario.side,
        style=scenario.style,
        leg_id=leg.leg_id,
        leg_role=leg.role,
        entry_band=leg.band,
        trigger_evidence=evidence,
        allocation_frac=leg.allocation_frac,
        reservation_group_id=f"reserve-{scenario.scenario_id}",
        invalidation=scenario.invalidation,
        payoff=scenario.payoff,
        created_at=evidence.observed_at,
        expires_at=scenario.expires_at,
    )


__all__ = ["build_entry_intent"]
