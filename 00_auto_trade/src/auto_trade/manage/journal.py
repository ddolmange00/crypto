"""Pure append-only decision-attribution contract (08 plan §1 ``journal.py``).

08 manage produces exactly one elected :class:`~auto_trade.manage.models.ManageDecision` per
position per tick. This module is the **pure record schema + codec** for the durable manage
decision journal (M9-a): it maps that elected decision — plus the suppressed alternatives, the R
coordinates already read this tick, and the assembled directive / add-intent summary — into ONE
frozen, JSON-round-trippable :class:`ManageDecisionRecord`.

Purity + point-in-time discipline:

* **No I/O.** The durable persistence is :class:`~auto_trade.infra.decision_journal.SqliteDecisionJournal`;
  this module only builds/serializes/validates the record. So the manage layer stays free of any
  store surface (mirrors ``manage.intent`` importing only frozen data types).
* **Point-in-time only (lookahead-free).** Every field is a value ALREADY READ for this tick's
  decision — the frame identity (``observed_at`` / ``position_version``), the elected + suppressed
  situations, the assembler reason, the directive's own execution parameters, and the R excursion
  scalars the app measured at the frame's observation instant. Nothing here recomputes a level or
  reaches a future bar; ``build_decision_record`` takes already-computed scalars and never derives
  a new one, so a decision record can never encode information the decision did not have.

Dualization boundary (M9-a is the content SSOT): the 09 point-in-time event ledger (M9-b) records a
REFERENCE event per manage decision carrying this record's :func:`decision_record_digest` plus the
routing labels only — never a copy of ``suppressed_situations`` / the R coordinates / the directive
parameters. Those live in exactly one place: the :class:`ManageDecisionRecord`.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Optional, Tuple

from auto_trade.manage.intent import (
    FlattenDirective,
    ManageIntent,
    ManageProtectiveDirective,
    ReduceDirective,
)
from auto_trade.manage.models import ManageDecision
from auto_trade.manage.ports import ManageFrame


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_text(value: str, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _require_optional_finite(value: Optional[float], name: str) -> Optional[float]:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError(f"{name} must be finite when present")
    return float(value)


def _require_optional_positive(value: Optional[float], name: str) -> Optional[float]:
    value = _require_optional_finite(value, name)
    if value is not None and value <= 0:
        raise ValueError(f"{name} must be positive when present")
    return value


def _require_optional_non_negative(value: Optional[float], name: str) -> Optional[float]:
    value = _require_optional_finite(value, name)
    if value is not None and value < 0:
        raise ValueError(f"{name} must be non-negative when present")
    return value


@dataclass(frozen=True)
class ManageDecisionRecord:
    """One durable, append-only attribution record for an elected manage decision (M9-a).

    Carries the elected decision's identity + routing (``situation`` / ``action`` / ``route`` /
    ``reason``), the FULL suppressed-situation set (M9 attribution reads it — a P3 TP1 suppressed by
    a co-firing P3 REGIME_TRANSITION must survive), the point-in-time R coordinates already measured
    this tick (``favorable_r`` / ``max_favorable_r`` — ``None`` when the risk denominator was
    unavailable), and a flat summary of whichever downstream was assembled (a risk-reducing
    ``directive`` OR a risk-increasing ``add`` — mutually exclusive, both ``None`` for a HOLD).

    The summary is FLAT (one scalar per parameter) rather than nested so the durable row is a plain
    column set and a later schema addition is a lossless append. All directive/add fields are ``None``
    for a HOLD / soft-abstain tick that assembled no downstream.
    """

    decision_id: str
    position_id: str
    frame_id: str
    observed_at: datetime
    # No-lookahead availability (Slice-10): the earliest instant this decision's evidence — INCLUDING
    # any kill-authority knowledge carried in ``situation`` / ``suppressed_situations`` — was durably
    # true. For a plain decision this equals ``observed_at`` (the frame watermark); for a decision whose
    # payload carries kill knowledge (an elected KILL_EXIT flatten OR a suppressed KILL_EXIT_REQUIRED)
    # it is ``max(watermark, max active-axis kill tripped_at)`` so a point-in-time replay never sees the
    # decision — via the RECORD, the M9-c content SSOT attribution reads directly — before the kill
    # actually tripped. Durable + immutable within the kill episode, so a crash-retry reproduces the
    # SAME value (the digest fold below stays idempotent).
    available_at: datetime
    position_version: int
    situation: str
    action: str
    route: str
    reason: str
    suppressed_situations: Tuple[str, ...]
    favorable_r: Optional[float]
    max_favorable_r: Optional[float]
    # Risk-reducing directive summary (execution parameters) — all None when no directive assembled.
    directive_action: Optional[str] = None
    directive_quantity: Optional[float] = None
    directive_close_position: Optional[bool] = None
    directive_stop_price: Optional[float] = None
    directive_residual_quantity: Optional[float] = None
    directive_full_close: Optional[bool] = None
    # Risk-increasing add-intent summary — all None when no add intent assembled.
    add_planned_leg_id: Optional[str] = None
    add_band_low: Optional[float] = None
    add_band_high: Optional[float] = None
    # Slice-11 (0-A honesty): False marks a LEGACY row whose stored payload predates ``available_at``
    # — the field above then holds the conservative ``observed_at`` fallback, which is a PLACEHOLDER,
    # not a measured availability. A legacy decision that carried kill knowledge could truly have become
    # available LATER than its watermark, and that instant is unrecoverable, so it is reported as
    # unverified rather than invented as fact. Derived at deserialization from the presence of the
    # payload key (never serialized, never digested) — every record built by ``build_decision_record``
    # is verified by construction.
    #
    # ``compare=False``: this is PROVENANCE about the payload, not payload content. It is deliberately
    # absent from the serialized form (a legacy row is never rewritten), so including it in equality
    # would make ``deserialize(serialize(record)) != record`` for a legacy record and fire a phantom
    # "round-trip mismatch" in ``learn.attribution.replay_decision_journal`` for every pre-Slice-10 row.
    available_at_verified: bool = field(default=True, compare=False)

    def __post_init__(self) -> None:
        for name in (
            "decision_id",
            "position_id",
            "frame_id",
            "situation",
            "action",
            "route",
            "reason",
        ):
            object.__setattr__(self, name, _require_text(getattr(self, name), name))
        _require_aware(self.observed_at, "observed_at")
        _require_aware(self.available_at, "available_at")
        if self.available_at < self.observed_at:
            raise ValueError("available_at must be at or after observed_at")
        if not isinstance(self.position_version, int) or isinstance(
            self.position_version, bool
        ):
            raise ValueError("position_version must be an int")
        if self.position_version < 0:
            raise ValueError("position_version must be non-negative")
        suppressed = tuple(
            _require_text(value, "suppressed situation") for value in self.suppressed_situations
        )
        object.__setattr__(self, "suppressed_situations", suppressed)
        object.__setattr__(
            self, "favorable_r", _require_optional_finite(self.favorable_r, "favorable_r")
        )
        object.__setattr__(
            self,
            "max_favorable_r",
            _require_optional_finite(self.max_favorable_r, "max_favorable_r"),
        )
        object.__setattr__(
            self,
            "directive_quantity",
            _require_optional_positive(self.directive_quantity, "directive_quantity"),
        )
        object.__setattr__(
            self,
            "directive_stop_price",
            _require_optional_positive(self.directive_stop_price, "directive_stop_price"),
        )
        object.__setattr__(
            self,
            "directive_residual_quantity",
            _require_optional_non_negative(
                self.directive_residual_quantity, "directive_residual_quantity"
            ),
        )
        object.__setattr__(
            self, "add_band_low", _require_optional_positive(self.add_band_low, "add_band_low")
        )
        object.__setattr__(
            self, "add_band_high", _require_optional_positive(self.add_band_high, "add_band_high")
        )
        if self.directive_action is not None:
            object.__setattr__(
                self,
                "directive_action",
                _require_text(self.directive_action, "directive_action"),
            )
        for name in ("directive_close_position", "directive_full_close"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, bool):
                raise ValueError(f"{name} must be boolean when present")
        if self.add_planned_leg_id is not None:
            object.__setattr__(
                self,
                "add_planned_leg_id",
                _require_text(self.add_planned_leg_id, "add_planned_leg_id"),
            )
        if (self.add_band_low is None) != (self.add_band_high is None):
            raise ValueError("add_band low/high must both be present or both absent")
        if (
            self.add_band_low is not None
            and self.add_band_high is not None
            and not self.add_band_low < self.add_band_high
        ):
            raise ValueError("add_band low must be below high")


def _directive_summary(
    directive: Optional[ManageProtectiveDirective],
) -> Mapping[str, object]:
    """Flat execution-parameter summary of an assembled risk-reducing directive (or all-None).

    Every risk-reducing directive (Reduce / Flatten / Tighten / Rearm) carries the SAME two frozen
    parts — a :class:`~auto_trade.execute.models.ManagementApproval` and a
    :class:`~auto_trade.manage.intent.BracketSupersede` — so the summary reads them uniformly and
    needs no per-type branch. ``None`` directive (HOLD / soft-abstain) leaves every field ``None``.
    """
    if directive is None:
        return {
            "directive_action": None,
            "directive_quantity": None,
            "directive_close_position": None,
            "directive_stop_price": None,
            "directive_residual_quantity": None,
            "directive_full_close": None,
        }
    approval = directive.approval
    supersede = directive.supersede
    return {
        "directive_action": approval.action.value,
        "directive_quantity": approval.quantity,
        "directive_close_position": approval.close_position,
        "directive_stop_price": approval.stop_price,
        "directive_residual_quantity": supersede.residual_quantity,
        "directive_full_close": supersede.full_close,
    }


def build_decision_record(
    *,
    decision: ManageDecision,
    frame: ManageFrame,
    directive: Optional[ManageProtectiveDirective],
    add_intent: Optional[ManageIntent],
    reason: str,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    available_at: Optional[datetime] = None,
) -> ManageDecisionRecord:
    """Assemble the durable record for an elected manage decision (pure — no I/O, no recompute).

    Reads the frame identity (``frame_id`` / ``observed_at`` / ``position_version``), the elected +
    suppressed situations, the assembler ``reason``, the assembled directive's own parameters, the
    add-intent band, and the already-measured R coordinates. Every value is point-in-time (measured
    for this tick's decision); nothing is re-derived, so the record cannot encode future information.
    A directive and an add intent are mutually exclusive by construction upstream (an ADD produces no
    protective directive); if both are somehow present that is a wiring defect — fail closed.

    ``available_at`` is the no-lookahead availability of the payload (Slice-10). ``None`` (the default,
    for a decision whose payload carries no kill-authority knowledge) falls back to the frame watermark
    — byte-identical to a plain decision. The caller passes ``max(watermark, kill tripped_at)`` when a
    kill fact is elected OR suppressed in this decision, so the RECORD (not only the 09 event) is
    replay-visible no earlier than the kill actually tripped.
    """
    # A REDUCE/FLATTEN directive (risk-reducing) with an ADD is genuinely contradictory — fail closed.
    # But a PROTECTIVE directive (TightenDirective/RearmDirective) MAY coexist with an add: the
    # augmentation lane (service.py — "PYRAMID격자 = ADD 증강 레인") deliberately raises the stop AND
    # adds to a winner in the SAME tick (Turtle 스탑인상+증량). The record carries directive_* AND add_*
    # fields (below), so both persist. The prior blanket "directive XOR add" guard silently DROPPED every
    # augmentation record (build raised → manage_execution swallowed it), making pyramiding invisible in
    # the journal (codex REFUTE 2026-07-23 — all Claude lenses missed it). (2026-07-23 latent-coupling fix.)
    if isinstance(directive, (ReduceDirective, FlattenDirective)) and add_intent is not None:
        raise ValueError(
            "a risk-reducing (REDUCE/FLATTEN) directive cannot carry an add intent"
        )
    summary = _directive_summary(directive)
    return ManageDecisionRecord(
        decision_id=decision.decision_id,
        position_id=decision.position_id,
        frame_id=frame.frame_id,
        observed_at=frame.observed_at,
        available_at=frame.observed_at if available_at is None else available_at,
        position_version=decision.position_version,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        reason=reason,
        suppressed_situations=tuple(s.value for s in decision.suppressed_situations),
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        directive_action=summary["directive_action"],
        directive_quantity=summary["directive_quantity"],
        directive_close_position=summary["directive_close_position"],
        directive_stop_price=summary["directive_stop_price"],
        directive_residual_quantity=summary["directive_residual_quantity"],
        directive_full_close=summary["directive_full_close"],
        add_planned_leg_id=None if add_intent is None else add_intent.planned_add_leg_id,
        add_band_low=None if add_intent is None else add_intent.add_band[0],
        add_band_high=None if add_intent is None else add_intent.add_band[1],
    )


def _record_payload(record: ManageDecisionRecord) -> Mapping[str, object]:
    """Canonical jsonable mapping of a record (deterministic key set; byte-stable round-trip)."""
    return {
        "decision_id": record.decision_id,
        "position_id": record.position_id,
        "frame_id": record.frame_id,
        "observed_at": record.observed_at.isoformat(),
        "available_at": record.available_at.isoformat(),
        "position_version": record.position_version,
        "situation": record.situation,
        "action": record.action,
        "route": record.route,
        "reason": record.reason,
        "suppressed_situations": list(record.suppressed_situations),
        "favorable_r": record.favorable_r,
        "max_favorable_r": record.max_favorable_r,
        "directive_action": record.directive_action,
        "directive_quantity": record.directive_quantity,
        "directive_close_position": record.directive_close_position,
        "directive_stop_price": record.directive_stop_price,
        "directive_residual_quantity": record.directive_residual_quantity,
        "directive_full_close": record.directive_full_close,
        "add_planned_leg_id": record.add_planned_leg_id,
        "add_band_low": record.add_band_low,
        "add_band_high": record.add_band_high,
    }


def _digest_payload(record: ManageDecisionRecord) -> Mapping[str, object]:
    """The DIGEST view of a record: the canonical payload MINUS ``available_at`` (Slice-11).

    ``available_at`` is point-in-time METADATA (when the payload's evidence became durable), not
    decision CONTENT — the decision itself is identical whether or not a kill trip pushed its
    availability forward. Excluding it from the digest is what makes the Slice-10 field addition a
    LOSSLESS schema extension:

      * a pre-Slice-10 row's stored ``payload_digest`` was computed over exactly this key set, so it
        still validates on read WITHOUT rewriting the row — and the 09 event ledger's
        ``record_digest`` references therefore stay 100% valid across the upgrade (the migration no
        longer needs to touch ``record_json`` / ``payload_digest`` at all);
      * an out-of-band edit of the durable row is still caught, because ``available_at`` integrity is
        cross-checked against its own durable column by the store's read guard.

    Divergence detection does NOT weaken: the store compares the stored ``available_at`` column
    alongside the digest, so a crash-replay presenting the same content with a DIFFERENT availability
    is still a conflict.
    """
    payload = dict(_record_payload(record))
    payload.pop("available_at", None)
    return payload


def serialize_decision_record(record: ManageDecisionRecord) -> str:
    """Serialize a record to a deterministic JSON string (byte-stable round-trip)."""
    return json.dumps(
        _record_payload(record), sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def deserialize_decision_record(encoded: str) -> ManageDecisionRecord:
    """Reconstruct a record from :func:`serialize_decision_record` output (round-trip inverse)."""
    payload = json.loads(encoded)
    observed_at = datetime.fromisoformat(payload["observed_at"])
    # Legacy tolerance (Slice-10 → corrected Slice-11): a pre-Slice-10 record_json has no
    # ``available_at``. Fall back to the watermark (``observed_at``) — the conservative value — but mark
    # the record ``available_at_verified=False`` so no consumer mistakes the placeholder for a measured
    # availability (0-A: the true instant is unrecoverable for such a row, so it is not invented as
    # fact). The durable row is NEVER rewritten to bake this fallback in: the digest excludes
    # ``available_at`` (see :func:`_digest_payload`), so a legacy row validates as stored and the 09
    # ledger's digest references stay intact.
    #
    # Consumer contract for the placeholder: it is never treated as a MEASURED instant where doing so
    # could defer availability — ``app.manage_execution`` adopts a stored record's ``available_at``
    # only when it is verified. ``learn.attribution`` does sort on it, because for a legacy row
    # ``observed_at`` is the only ordering signal that exists and dropping the row would lose the
    # attribution outright; that ordering is exactly the pre-Slice-10 behaviour, not a new claim.
    available_raw = payload.get("available_at")
    available_at = (
        observed_at if available_raw is None else datetime.fromisoformat(available_raw)
    )
    return ManageDecisionRecord(
        available_at_verified=available_raw is not None,
        decision_id=payload["decision_id"],
        position_id=payload["position_id"],
        frame_id=payload["frame_id"],
        observed_at=observed_at,
        available_at=available_at,
        position_version=payload["position_version"],
        situation=payload["situation"],
        action=payload["action"],
        route=payload["route"],
        reason=payload["reason"],
        suppressed_situations=tuple(payload["suppressed_situations"]),
        favorable_r=payload["favorable_r"],
        max_favorable_r=payload["max_favorable_r"],
        directive_action=payload["directive_action"],
        directive_quantity=payload["directive_quantity"],
        directive_close_position=payload["directive_close_position"],
        directive_stop_price=payload["directive_stop_price"],
        directive_residual_quantity=payload["directive_residual_quantity"],
        directive_full_close=payload["directive_full_close"],
        add_planned_leg_id=payload["add_planned_leg_id"],
        add_band_low=payload["add_band_low"],
        add_band_high=payload["add_band_high"],
    )


def decision_record_digest(record: ManageDecisionRecord) -> str:
    """Deterministic sha256 over the record's CONTENT payload (``available_at`` excluded, Slice-11).

    Folded into the durable journal's idempotency guard (a re-recorded decision must be byte-identical)
    AND carried by the 09 point-in-time reference event as the integrity link back to this record
    (the 09 ledger holds the digest, never a copy of the record's content — the dualization boundary).

    The digest is taken over :func:`_digest_payload`, NOT the serialized row: ``available_at`` is
    availability metadata whose own durable column carries its integrity, and excluding it keeps the
    digest — hence every already-published 09 reference — stable across the Slice-10 field addition.
    See :func:`legacy_inclusive_record_digest` for the Slice-10-era formula the store still accepts.
    """
    return hashlib.sha256(
        json.dumps(
            _digest_payload(record), sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def legacy_inclusive_record_digest(record: ManageDecisionRecord) -> str:
    """The SLICE-10-era digest: sha256 over the full serialized payload, ``available_at`` INCLUDED.

    Rows committed while Slice-10 was live carry this value in ``payload_digest``, and any 09
    reference event minted in that window links by it. Slice-11 must therefore RECOGNIZE that formula
    rather than recompute over those rows: re-stamping them would invalidate exactly the cross-plane
    links this slice exists to protect (the same defect, one cohort over). The durable store accepts
    either formula on read and leaves the stored digest untouched, so BOTH cohorts' links keep
    resolving and no row is ever rewritten.

    This is version tolerance, NOT weakened tamper detection: both formulas are a sha256 over the
    record's full content, so neither admits a content change.
    """
    return hashlib.sha256(serialize_decision_record(record).encode()).hexdigest()


__all__ = [
    "ManageDecisionRecord",
    "build_decision_record",
    "decision_record_digest",
    "legacy_inclusive_record_digest",
    "deserialize_decision_record",
    "serialize_decision_record",
]
