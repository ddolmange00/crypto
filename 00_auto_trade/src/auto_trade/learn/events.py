"""Canonical immutable event envelope for the learning evidence plane."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Mapping, Optional


_SECRET_KEYS = {
    "api_key",
    "apikey",
    "secret",
    "api_secret",
    "signature",
    "authorization",
    "access_token",
    "refresh_token",
    "private_key",
    "x_mbx_apikey",
}


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _reject_secrets(value: object) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            normalized = str(key).strip().lower().replace("-", "_")
            if normalized in _SECRET_KEYS:
                raise ValueError(f"secret field is forbidden: {key}")
            _reject_secrets(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            _reject_secrets(nested)


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(nested) for key, nested in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(nested) for nested in value)
    return value


def _jsonable(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(nested) for key, nested in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(nested) for nested in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


@dataclass(frozen=True)
class EventEnvelope:
    event_id: str
    event_type: str
    schema_version: int
    source: str
    source_sequence: str
    payload: Mapping[str, object]
    payload_digest: str
    event_time: datetime
    observed_at: datetime
    ingested_at: datetime
    available_at: datetime
    frame_id: Optional[str] = None
    decision_id: Optional[str] = None
    scenario_id: Optional[str] = None
    thesis_id: Optional[str] = None
    strategy_id: Optional[str] = None
    position_id: Optional[str] = None
    approval_id: Optional[str] = None
    reservation_id: Optional[str] = None
    client_order_id: Optional[str] = None
    venue_order_id: Optional[str] = None
    prior_event_id: Optional[str] = None
    code_version: Optional[str] = None
    policy_version: Optional[str] = None
    model_version: Optional[str] = None
    config_digest: Optional[str] = None


def build_event(
    *,
    event_type: str,
    source: str,
    source_sequence: str,
    payload: Mapping[str, object],
    event_time: datetime,
    observed_at: datetime,
    ingested_at: datetime,
    available_at: datetime,
    schema_version: int,
    frame_id: Optional[str] = None,
    decision_id: Optional[str] = None,
    scenario_id: Optional[str] = None,
    thesis_id: Optional[str] = None,
    strategy_id: Optional[str] = None,
    position_id: Optional[str] = None,
    approval_id: Optional[str] = None,
    reservation_id: Optional[str] = None,
    client_order_id: Optional[str] = None,
    venue_order_id: Optional[str] = None,
    prior_event_id: Optional[str] = None,
    code_version: Optional[str] = None,
    policy_version: Optional[str] = None,
    model_version: Optional[str] = None,
    config_digest: Optional[str] = None,
) -> EventEnvelope:
    event_type = _text(event_type, "event_type")
    source = _text(source, "source")
    source_sequence = _text(source_sequence, "source_sequence")
    if schema_version < 1:
        raise ValueError("schema_version must be positive")
    for name, value in (
        ("event_time", event_time),
        ("observed_at", observed_at),
        ("ingested_at", ingested_at),
        ("available_at", available_at),
    ):
        _aware(value, name)
    if not observed_at <= ingested_at <= available_at:
        raise ValueError("event clock order must satisfy observed <= ingested <= available")
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")
    _reject_secrets(payload)
    encoded = json.dumps(
        _jsonable(payload), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    payload_digest = hashlib.sha256(encoded.encode()).hexdigest()
    references = {
        "frame_id": frame_id,
        "decision_id": decision_id,
        "scenario_id": scenario_id,
        "thesis_id": thesis_id,
        "strategy_id": strategy_id,
        "position_id": position_id,
        "approval_id": approval_id,
        "reservation_id": reservation_id,
        "client_order_id": client_order_id,
        "venue_order_id": venue_order_id,
        "prior_event_id": prior_event_id,
        "code_version": code_version,
        "policy_version": policy_version,
        "model_version": model_version,
        "config_digest": config_digest,
    }
    references = {
        name: _text(value, name) if value is not None else None
        for name, value in references.items()
    }
    canonical_clocks = tuple(
        value.astimezone(timezone.utc).isoformat()
        for value in (event_time, observed_at, ingested_at, available_at)
    )
    identity = "|".join(
        (
            event_type,
            source,
            source_sequence,
            str(schema_version),
            payload_digest,
            *canonical_clocks,
            *(references[name] or "" for name in sorted(references)),
        )
    )
    event_id = f"event-{hashlib.sha256(identity.encode()).hexdigest()[:32]}"
    return EventEnvelope(
        event_id=event_id,
        event_type=event_type,
        schema_version=schema_version,
        source=source,
        source_sequence=source_sequence,
        payload=_freeze(payload),
        payload_digest=payload_digest,
        event_time=event_time,
        observed_at=observed_at,
        ingested_at=ingested_at,
        available_at=available_at,
        **references,
    )


__all__ = ["EventEnvelope", "build_event"]
