"""Shared immutable provider deliveries and strict JSON normalization helpers."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import math
from types import MappingProxyType
from typing import Mapping

from auto_trade.market_data.models import SourceAvailability, SourceMetricIdentity
from auto_trade.storage.source_availability import source_revision_id

MAX_PAYLOAD_BYTES = 2 * 1024 * 1024


class ProviderPayloadError(ValueError):
    """A malformed or definition-incompatible provider response; no raw in errors."""


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


def _thaw(value: object) -> object:
    """Return fresh exact JSON dict/list trees, rejecting lossy conversions."""
    if isinstance(value, Mapping):
        if not all(type(key) is str for key in value):
            raise ValueError("provider JSON keys must be strings")
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in value]
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError("provider value/domain must be finite JSON")


@dataclass(frozen=True)
class ParsedSourceMetric:
    """Common delivery result shared by the two source adapters.

    ``available_at`` must be supplied by the caller's completed raw capture.
    This result neither commits the capture nor claims runtime wiring.
    """

    availability: SourceAvailability
    value: object = field(repr=False)
    raw_payload: bytes = field(repr=False)
    coverage_domain: Mapping[str, object] = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.raw_payload, bytes):
            raise ValueError("raw_payload must preserve response bytes")
        if hashlib.sha256(self.raw_payload).hexdigest() != self.availability.raw_digest:
            raise ValueError("raw payload digest mismatch")
        if not isinstance(self.coverage_domain, Mapping):
            raise ValueError("coverage_domain must be a JSON object")
        if _digest(_thaw(self.coverage_domain)) != self.availability.coverage_domain_digest:
            raise ValueError("coverage domain digest mismatch")
        _thaw(self.value)
        object.__setattr__(self, "value", _freeze(self.value))
        object.__setattr__(self, "coverage_domain", _freeze(self.coverage_domain))

    def append_arguments(self) -> dict:
        """Arguments for ``SourceAvailabilityStore.append(**result.append_arguments())``.

        Caller edits cannot mutate this delivery or a later payload. Bytes and
        availability retain their original identities and digest bindings.
        """
        return {"availability": self.availability, "raw_payload": self.raw_payload,
                "value": _thaw(self.value), "coverage_domain": _thaw(self.coverage_domain)}


def _decode_payload(raw: bytes) -> object:
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_PAYLOAD_BYTES:
        raise ProviderPayloadError("invalid_payload_size")

    def pairs(items):
        value = {}
        for key, item in items:
            normalized = key.lower().replace("-", "_")
            if normalized in {"api_key", "cg_api_key", "x_api_key", "authorization",
                              "cookie", "access_token", "token", "secret", "signature"}:
                raise ProviderPayloadError("credential_in_payload")
            if key in value:
                raise ProviderPayloadError("duplicate_json_key")
            value[key] = item
        return value

    def invalid_constant(_):
        raise ProviderPayloadError("nonfinite_json")

    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                            parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise ProviderPayloadError("invalid_json_payload") from None

    def check(value, depth=0):
        if depth > 32:
            raise ProviderPayloadError("payload_nesting_limit")
        if isinstance(value, float) and not math.isfinite(value):
            raise ProviderPayloadError("nonfinite_json")
        if isinstance(value, dict):
            for child in value.values():
                check(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                check(child, depth + 1)

    check(result)
    return result


def _number(value: object, *, nonnegative: bool = True, string: bool = False) -> float:
    if type(value) not in ((int, float, str) if string else (int, float)):
        raise ProviderPayloadError("invalid_numeric_type")
    try:
        result = float(value)
    except (ValueError, OverflowError):
        raise ProviderPayloadError("invalid_number") from None
    if not math.isfinite(result) or (nonnegative and result < 0):
        raise ProviderPayloadError("nonfinite_or_negative_number")
    return result


def _epoch(value: object) -> datetime:
    if type(value) is not int or value < 0:
        raise ProviderPayloadError("timestamp_must_be_integer_seconds")
    try:
        return datetime.fromtimestamp(value, timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise ProviderPayloadError("timestamp_out_of_range") from None


def _result(*, identity: SourceMetricIdentity, raw_payload: bytes, receipt_id: str,
            received_at: datetime, available_at: datetime, coordinates: object,
            revision_data: object, domain: dict, value: object, status: str,
            reason: str, evidence_kind: str = "observation", measurement_start=None,
            measurement_end=None, computed_at=None, visibility="received_only",
            admissibility="unusable", numerator=None, denominator=None,
            proxy_definition=None, expires_at=None) -> ParsedSourceMetric:
    # revision_data remains a compatible keyword for existing parser callers.
    # Their partial hash hint no longer overrides the full semantic store contract.
    metadata = SourceAvailability(
        identity=identity, observation_key=_digest([identity.digest, coordinates]),
        evidence_kind=evidence_kind, measurement_start=measurement_start,
        measurement_end=measurement_end, model_issued_at=None,
        forecast_target_start=None, forecast_target_end=None, computed_at=computed_at,
        published_at=None, received_at=received_at, available_at=available_at,
        # The generic store contract binds all semantic fields below. Raw bytes
        # belong to receipts, and may contain unrelated points or different JSON.
        revision_id="semantic-content-pending",
        supersedes_revision_id=None, revision_order=None,
        # One HTTP receipt can deliver several metrics, including empty series.
        receipt_id=_digest([receipt_id, identity.digest, coordinates]),
        raw_digest=hashlib.sha256(raw_payload).hexdigest(), status=status,
        coverage_basis=str(domain["basis"]), coverage_domain_digest=_digest(domain),
        coverage_numerator=numerator, coverage_denominator=denominator, exhaustive=False,
        proxy_definition_digest=proxy_definition, computation_admissibility=admissibility,
        admissibility_reason=reason, historical_visibility=visibility, expires_at=expires_at,
    )
    metadata = replace(metadata, revision_id=source_revision_id(metadata, value=value, coverage_domain=domain))
    return ParsedSourceMetric(metadata, value, raw_payload, domain)


def unavailable_source_metric(identity: SourceMetricIdentity, *, status: str,
                              received_at: datetime, available_at: datetime,
                              receipt_id: str) -> ParsedSourceMetric:
    """Represent transport/entitlement failure without inventing a numeric zero."""
    if status not in {"missing", "unsupported", "auth_required", "rate_limited", "invalid", "error"}:
        raise ValueError("expected unavailable transport status")
    return _result(identity=identity, raw_payload=b"", receipt_id=receipt_id,
                   received_at=received_at, available_at=available_at,
                   coordinates={"unavailable": True}, revision_data={"status": status},
                   domain={"basis": "response", "received_numeric_values": 0}, value=None,
                   status=status, reason=status,
                   evidence_kind="model" if identity.provider == "coinglass" else "observation")


