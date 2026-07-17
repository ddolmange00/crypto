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
from auto_trade.scenario.edge import CellKey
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


def expected_entry_intent_payload_digest(intent: EntryIntent) -> str:
    """Recompute the immutable intent digest from its carried payload facts."""

    return _digest(
        {
            "scenario_id": intent.scenario_id,
            "leg_id": intent.leg_id,
            "decision_id": intent.decision_id,
            "scenario_digest": intent.scenario_digest,
            "thesis_id": intent.thesis_id,
            "strategy_id": intent.strategy_id,
            "blueprint_id": intent.blueprint_id,
            "blueprint_version": intent.blueprint_version,
            "scenario_frame_id": intent.scenario_frame_id,
            "symbol": intent.symbol,
            "side": intent.side,
            "style": intent.style,
            "cell_key": intent.cell_key,
            "leg_role": intent.leg_role,
            "trigger_evidence": intent.trigger_evidence,
            "entry_band": intent.entry_band,
            "allocation_frac": intent.allocation_frac,
            "reservation_group_id": intent.reservation_group_id,
            "invalidation": intent.invalidation,
            "payoff": intent.payoff,
            "created_at": intent.created_at,
            "expires_at": intent.expires_at,
        }
    )


def build_entry_intent(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    evidence: TriggerEvidence,
    *,
    decision_id: str,
    cell_key: CellKey,
) -> EntryIntent:
    owned = next((item for item in scenario.legs if item.leg_id == leg.leg_id), None)
    if owned is None or owned != leg:
        raise ValueError("leg is not owned by scenario")
    if (
        cell_key.strategy_id != scenario.strategy_id
        or cell_key.side is not scenario.side
        or cell_key.style != scenario.style
    ):
        raise ValueError("scenario and CellKey identity mismatch")
    logical_key = {
        "scenario_id": scenario.scenario_id,
        "leg_id": leg.leg_id,
        "decision_id": decision_id,
    }
    intent_id = f"entry-{_digest(logical_key)[:24]}"
    payload = {
        **logical_key,
        "scenario_digest": scenario.input_digest,
        "thesis_id": scenario.thesis_plan.thesis_id,
        "strategy_id": scenario.strategy_id,
        "blueprint_id": scenario.blueprint_id,
        "blueprint_version": scenario.blueprint_version,
        "scenario_frame_id": scenario.frame_id,
        "symbol": scenario.symbol,
        "side": scenario.side,
        "style": scenario.style,
        "cell_key": cell_key,
        "leg_role": leg.role,
        "trigger_evidence": evidence,
        "entry_band": leg.band,
        "allocation_frac": leg.allocation_frac,
        "reservation_group_id": f"reserve-{scenario.scenario_id}",
        "invalidation": scenario.invalidation,
        "payoff": scenario.payoff,
        "created_at": evidence.observed_at,
        "expires_at": scenario.expires_at,
    }
    return EntryIntent(
        intent_id=intent_id,
        payload_digest=_digest(payload),
        decision_id=decision_id,
        scenario_id=scenario.scenario_id,
        scenario_digest=scenario.input_digest,
        thesis_id=scenario.thesis_plan.thesis_id,
        strategy_id=scenario.strategy_id,
        blueprint_id=scenario.blueprint_id,
        blueprint_version=scenario.blueprint_version,
        scenario_frame_id=scenario.frame_id,
        frame_id=evidence.frame_id,
        symbol=scenario.symbol,
        side=scenario.side,
        style=scenario.style,
        cell_key=cell_key,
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


__all__ = ["build_entry_intent", "expected_entry_intent_payload_digest"]
