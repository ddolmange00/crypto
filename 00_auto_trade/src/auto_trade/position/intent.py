"""Pure lane assemblers: ManageDecision -> typed downstream directive (42f).

08 manage produces exactly one :class:`~auto_trade.position.models.ManageDecision` per tick.
This module turns that decision into the *declarative* payload the downstream layer consumes —
no I/O, no order submission, no broker/effect-store access. Lanes are keyed by the decision's
``required_downstream_route``:

* ``RISK_INCREASE`` (ADD_PARTIAL) -> :class:`ManageIntent`, a quantity- and leverage-free
  entry mirror handed to 06. Sizing/leverage are 06's alone (Goal.md §4.3); this intent only
  carries the logical identity, the ``cell_key`` (06 edge cross-check), and the add band.
* ``RISK_REDUCE`` -> a directive bound to a :class:`BracketSupersede` so the live protective
  bracket is always reconciled with the post-action residual:
    - PARTIAL_EXIT -> :class:`ReduceDirective` (partial market REDUCE + all-legs supersede)
    - FULL_EXIT / EXIT_ONLY -> :class:`FlattenDirective` (immediate full REDUCE close_position
      flatten + all-legs supersede, no re-arm — the 42-design-pass full-close contract that
      supersedes the older resting-PROTECT scheme)
    - TIGHTEN_STOP -> :class:`TightenDirective` (CAS-improved PROTECT stop, stop-leg supersede)
    - REARM_PROTECTION -> :class:`RearmDirective` (protection-debt recovery; re-arms a stop even
      when it does not improve, only a *retreat* is blocked)
    - PROTECT_OR_EXIT -> re-arm when a stop source exists, else flatten (protection impossible)
  The soft (CAS/routing) builders return a :class:`DirectiveOutcome` (``directive`` + ``reason``)
  so 42h can journal *why* a P0 protective move did or did not assemble.

Import discipline (08 purity): this layer imports only *frozen data types* from
:mod:`auto_trade.execution.models` (``ManagementApproval`` / ``OrderAction`` / ``PositionRef``)
and a :class:`~auto_trade.setup.edge.CellKey` — never a broker, effect store, or an
order-submission path — so the manage layer stays free of any execution surface.

42h wiring contract (consumed by the later app-layer manage tick — not code here):
  1. ``supersede.residual_quantity`` is derived from the *snapshot* open quantity. 42h must
     re-compute the residual from the real post-fill quantity and re-arm against that; a
     residual/bracket mismatch fails closed (effect_store.py:2737-2745) and is retried next
     tick — intended self-healing, never a lost protective move.
  2. 42h claims with a residual-quantity bound and re-confirms the open position before placing
     the reduce/flatten; a snapshot drift where the sized quantity exceeds the fresh fill is
     rejected (execute build_reduce_order) and retried.
  3. ``CANCEL_RESTING`` (MF6 resting-order conflict) is now built (42j-b): :func:`build_cancel_resting_directive`
     assembles a :class:`CancelRestingDirective`, a DECLARATIVE planned-rung-retirement payload — NOT a
     physical order cancel (the 08 lane holds no resting physical order; the planned add rung lives only in
     the scenario store). The app-layer tick lands it as a durable scenario-store leg CAS to INVALIDATED
     so a future LADDER can never re-arm the rung. It is disjoint from
     :data:`auto_trade.storage.recovery.RecoveryAction.CANCEL_RISK_INCREASING_RESTING`: that is an
     ACCOUNT-degradation lane (cancels every risk-increasing resting order in bulk when effect-truth is
     unknown / protection debt exists), whereas this manage-grid CANCEL_RESTING is a PER-POSITION
     thesis-invalidation judgment that retires ONE planned rung — complementary triggers/scopes, not a
     dualized SSOT.

Digest note: the canonical payload hasher below is re-implemented (not imported from
``entry/idempotency.py``) on purpose — importing it would add a manage(08) -> entry(05)
dependency for a pure stdlib hashing primitive. The payloads here are built from primitives, so
the small ``_digest`` is self-contained and cannot drift on business logic.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum
from typing import Mapping, Optional, Tuple, Union

from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef
from auto_trade.position.models import DownstreamRoute, ManageAction, ManageDecision
from auto_trade.position.ports import ManageFrame
from auto_trade.position.stops import apply_stop_update, enforce_no_retreat
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

# Residual smaller than this fraction of the open is step-size-class dust: 42h could not place a
# reduce that small, and a dust re-arm would trip the exit-tick full-position balance — so a
# PARTIAL_EXIT that would leave sub-dust residual is a full close and must take that path.
DUST_RESIDUAL_FRACTION = 1e-4

# Typed outcome reasons (42h journals these; the CAS pair mirrors stops.apply_stop_update).
REASON_ACCEPTED = "accepted"
REASON_STALE_VERSION = "stale_version"
REASON_NO_IMPROVEMENT = "no_improvement"
REASON_NO_IMPROVEMENT_REARM_PROCEEDED = "no_improvement_rearm_proceeded"
REASON_NO_STOP_SOURCE = "no_stop_source"


class SupersedeScope(str, Enum):
    """Which protective legs a supersede cancels before 42h re-arms.

    ``STOP_LEG_ONLY`` — a tighten / re-arm replaces the STOP leg while any TP leg is preserved
    (avoids the TP-loss / double-bracket class). ``ALL_PROTECTIVE_LEGS`` — a partial reduce or a
    full flatten cancels every protective leg (the residual, or nothing, is re-armed).
    """

    STOP_LEG_ONLY = "stop_leg_only"
    ALL_PROTECTIVE_LEGS = "all_protective_legs"


def _text(value: str, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _ttl(ttl_sec: float) -> timedelta:
    if (
        isinstance(ttl_sec, bool)
        or not isinstance(ttl_sec, (int, float))
        or not math.isfinite(ttl_sec)
        or ttl_sec <= 0
    ):
        raise ValueError("ttl_sec must be finite and positive")
    return timedelta(seconds=ttl_sec)


def _validate_band(band: Tuple[float, float]) -> Tuple[float, float]:
    if not isinstance(band, tuple) or len(band) != 2:
        raise ValueError("add_band must be a (low, high) tuple")
    for value in band:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError("add_band bounds must be finite and positive")
    if not band[0] < band[1]:
        raise ValueError("add_band low must be below high")
    return float(band[0]), float(band[1])


def _digest(payload: dict) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _sha24(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def _require_route(decision: ManageDecision, expected: DownstreamRoute) -> None:
    if decision.required_downstream_route is not expected:
        raise ValueError(
            f"decision route {decision.required_downstream_route.value} is not "
            f"{expected.value} for this assembler lane"
        )


def _open_qty(position) -> float:
    quantity = position.open_quantity
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("directive requires a positive open quantity")
    return float(quantity)


def _require_loss_side(side: Side, stop: float, mark: float) -> None:
    """Reject a protective stop on the wrong side of the mark (would fire immediately)."""
    if side is Side.LONG and not stop < mark:
        raise ValueError("long protective stop must sit below the mark")
    if side is Side.SHORT and not stop > mark:
        raise ValueError("short protective stop must sit above the mark")


def _position_ref(frame: ManageFrame) -> PositionRef:
    position = frame.position
    return PositionRef(
        scenario_id=position.scenario_id,
        leg_id=position.leg_id,
        symbol=position.symbol,
        side=position.side,
    )


def _approval_id(decision: ManageDecision, frame: ManageFrame) -> str:
    # Derives from idempotency_key (which folds the geometry digest, F3) so a moved stop or a
    # changed fraction yields a distinct approval id — 07's ledger cannot dedup two economically
    # different management effects onto one approval. The leg is the position's own leg_id
    # (frame identity, 42h) — a management order shares its parent position's leg.
    return f"mnga-{_sha24('|'.join((decision.idempotency_key, frame.position.leg_id, decision.action.value)))}"


# ============================ ADD lane (RISK_INCREASE) =======================


@dataclass(frozen=True)
class ManageIntent:
    """Quantity- and leverage-free add intent handed to 06 (EntryIntent mirror).

    Carries no sizing field (quantity/leverage are 06's alone, Goal.md §4.3). It carries the
    logical identity, the ``cell_key`` (so 06 can cross-check ``edge.cell_key == intent.cell_key``),
    the concrete add band (single source: ``decision.proposed_geometry.add_band``), and a
    deterministic id/digest for exactly-once.

    ADD identity (42i-f, lead judgment 2) — TWO identities, one physical, one for bookkeeping:

    * ``leg_id`` = the position's PARENT leg. The physical order, the effect-store blend accounting
      (an ADD fill folds into the SAME position row keyed by ``scenario_id:leg_id:symbol:side``,
      weighted-average entry — effect_store.py:2962-2983 / _position_id:3305-3316) and the protective
      re-arm all use this so the ADD grows the existing position rather than opening a phantom row.
    * ``planned_add_leg_id`` = the SCENARIO's planned add-leg id (a distinct ladder rung / pyramid
      target id). ONLY the consumption bookkeeping uses it: 06's ``leg_already_consumed`` compares it
      against ``position.consumed_leg_ids`` (the planned add-legs already filled), so re-firing the
      same rung is idempotently blocked while the parent leg — shared by every add to this position —
      is never falsely reported as consumed.
    """

    manage_intent_id: str
    payload_digest: str
    decision_id: str
    idempotency_key: str
    position_id: str
    position_version: int
    scenario_id: str
    leg_id: str
    planned_add_leg_id: str
    symbol: str
    side: Side
    cell_key: CellKey
    add_band: Tuple[float, float]
    created_at: datetime
    expires_at: datetime
    # Fixed reward coordinate for THIS add, measured at the target band edge nearest entry.
    # ``None`` is legal for a genuinely signal-driven/open-runway add with no fixed objective.
    target_near_edge: Optional[float] = None
    # Birth-plan LEG1 edge used to reprice a LADDER rung under the CURRENT runtime fee policy.
    # None distinguishes a dynamic PYRAMID add from a persisted pullback ladder.
    ladder_entry_near_edge: Optional[float] = None
    # PYR-1 cushion bound (quant REFUTE S1): the largest add quantity that leaves the position PROVEN
    # after the blended fill (``adds.proof_preserving_add_quantity_cap``). It is NOT a sizing decision
    # — 06 still owns sizing and min-combines this as ONE MORE cap candidate, so the final quantity is
    # ``min(every existing budget, max_add_quantity)``. ``None`` = the bound does not apply (an
    # unproven position, e.g. an underwater LADDER rung), never "unbounded by policy".
    max_add_quantity: Optional[float] = None

    def __post_init__(self) -> None:
        for name in (
            "manage_intent_id",
            "payload_digest",
            "decision_id",
            "idempotency_key",
            "position_id",
            "scenario_id",
            "leg_id",
            "planned_add_leg_id",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        if not isinstance(self.cell_key, CellKey):
            raise ValueError("cell_key must be a CellKey")
        if self.cell_key.side is not self.side:
            raise ValueError("intent and cell_key side mismatch")
        if self.position_version < 0:
            raise ValueError("position_version must be non-negative")
        object.__setattr__(self, "add_band", _validate_band(self.add_band))
        if self.target_near_edge is not None:
            target = self.target_near_edge
            if (
                isinstance(target, bool)
                or not isinstance(target, (int, float))
                or not math.isfinite(target)
                or target <= 0
            ):
                raise ValueError("target_near_edge must be finite and positive")
            low, high = self.add_band
            long_bad = self.side is Side.LONG and target <= high
            short_bad = self.side is Side.SHORT and target >= low
            if long_bad or short_bad:
                raise ValueError("target_near_edge must be beyond the add band in the gain direction")
            object.__setattr__(self, "target_near_edge", float(target))
        ladder_entry = self.ladder_entry_near_edge
        if ladder_entry is not None:
            if (
                isinstance(ladder_entry, bool)
                or not isinstance(ladder_entry, (int, float))
                or not math.isfinite(ladder_entry)
                or ladder_entry <= 0
            ):
                raise ValueError("ladder_entry_near_edge must be finite and positive")
            low, high = self.add_band
            long_bad = self.side is Side.LONG and ladder_entry <= high
            short_bad = self.side is Side.SHORT and ladder_entry >= low
            if long_bad or short_bad:
                raise ValueError(
                    "ladder_entry_near_edge must be beyond the add band toward the original entry"
                )
            object.__setattr__(self, "ladder_entry_near_edge", float(ladder_entry))
        max_add_quantity = self.max_add_quantity
        if max_add_quantity is not None:
            if (
                isinstance(max_add_quantity, bool)
                or not isinstance(max_add_quantity, (int, float))
                or not math.isfinite(max_add_quantity)
                or max_add_quantity <= 0
            ):
                # A zero/negative cushion means NO add is affordable; the assembler must abstain
                # rather than emit an intent 06 could only deny (never a silently unbounded add).
                raise ValueError("max_add_quantity must be finite and positive when present")
            object.__setattr__(self, "max_add_quantity", float(max_add_quantity))
        _aware(self.created_at, "created_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.created_at:
            raise ValueError("intent must expire after creation")


# Sentinel digest for the pre-hash ManageIntent build below (must pass the non-empty field
# guard). The real digest is stamped over the *normalized* intent immediately after (F6).
_PENDING_DIGEST = "pending"


def canonical_add_intent_payload(intent: "ManageIntent") -> Mapping[str, object]:
    """The single canonical hashing payload for a ManageIntent (F6 SSOT).

    Built from the intent's *already-normalized* fields, so the producer (:func:`build_add_intent`)
    and 06's verifier (``risk.management.expected_manage_intent_payload_digest``) hash byte-for-byte
    the same bytes. Consumers must not hand-copy this dict.

    RUNG-STABLE digest (grok S1-1): the payload is the intent's ECONOMIC-RUNG identity —
    ``position_id`` / ``position_version`` / ``scenario_id`` / ``leg_id`` (parent) /
    ``planned_add_leg_id`` (rung) / ``symbol`` / ``side`` / ``cell_key`` / ``add_band`` /
    ``target_near_edge`` / ``ladder_entry_near_edge``. The per-tick
    provenance (``decision_id`` / ``idempotency_key`` — both fold the per-tick ``frame_id``) and the
    per-tick freshness (``created_at`` / ``expires_at``) are DELIBERATELY EXCLUDED so the SAME rung
    re-assembled on a later tick yields the SAME digest (and the SAME rung-stable
    ``manage_intent_id``), letting 07's exactly-once ledger dedup a double-submit of one rung. Those
    excluded fields remain on the intent: 06 validates freshness against the actual
    ``created_at`` / ``expires_at`` values directly (not via the digest), and ``decision_id`` stays
    for attribution. A change that IS economically real (a moved band, an advanced position_version,
    a different rung or fixed reward coordinate) still changes the digest.
    """
    return {
        "position_id": intent.position_id,
        "position_version": intent.position_version,
        "scenario_id": intent.scenario_id,
        "leg_id": intent.leg_id,
        "planned_add_leg_id": intent.planned_add_leg_id,
        "symbol": intent.symbol,
        "side": intent.side.value,
        "cell_key": {
            "strategy_id": intent.cell_key.strategy_id,
            "regime": intent.cell_key.regime,
            "side": intent.cell_key.side.value,
            "style": intent.cell_key.style,
        },
        "add_band": [intent.add_band[0], intent.add_band[1]],
        "target_near_edge": intent.target_near_edge,
        "ladder_entry_near_edge": intent.ladder_entry_near_edge,
        # PYR-1: the cushion bound is ECONOMIC (it caps 06's sizing), so it belongs in the digest —
        # a tampered/drifted bound must not pass 06's payload-digest integrity check.
        "max_add_quantity": intent.max_add_quantity,
    }


def manage_intent_payload_digest(intent: "ManageIntent") -> str:
    """Deterministic sha256 over the canonical (normalized) ManageIntent payload."""
    return _digest(canonical_add_intent_payload(intent))


def build_add_intent(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    cell_key: CellKey,
    planned_add_leg_id: str,
    created_at: datetime,
    ttl_sec: float,
    ladder_entry_near_edge: Optional[float] = None,
    max_add_quantity: Optional[float] = None,
) -> ManageIntent:
    """Assemble the risk-increasing ManageIntent for an ADD_PARTIAL decision.

    Raises ``ValueError`` on a non-RISK_INCREASE route, a non-ADD action, a missing
    ``proposed_geometry.add_band`` (the single band source, F8), an empty ``planned_add_leg_id``, or
    a cell_key/side mismatch. The intent is constructed first (so every identity field is normalized)
    and its digest is then stamped from :func:`manage_intent_payload_digest` — the same SSOT 06
    recomputes with (F6).

    ADD IDENTITY CONTRACT (42i-f, lead judgment 2 — resolves the prior LATENT COUPLING): the intent
    carries TWO leg identities. ``leg_id`` is the position's PARENT leg (``frame.position.leg_id`` —
    42h frame identity), used for the physical order, the effect-store blend (an ADD fill folds into
    the SAME position row keyed by ``scenario_id:leg_id:symbol:side``, weighted-average entry) and
    the protective re-arm. ``planned_add_leg_id`` is the SCENARIO's planned add-leg id (a distinct
    ladder rung / pyramid target), supplied by the P5 fact producer (:mod:`auto_trade.position.adds`).
    ONLY the consumption bookkeeping uses it: 06 compares ``intent.planned_add_leg_id`` against
    ``position.consumed_leg_ids`` for ``leg_already_consumed``, so re-firing the same rung is blocked
    while the parent leg (shared by every add) is never falsely reported consumed. The manage-intent
    id AND the payload digest are RUNG-STABLE (grok S1-1) — keyed on position + rung id + position
    version + add band + fixed reward coordinate, with no per-tick frame/decision/freshness — so the SAME rung re-assembled on a
    later tick dedups at 07's exactly-once ledger; two distinct rungs (or a moved band / advanced
    version, fixed target, or ladder economics reference) stay distinct.
    """
    _require_route(decision, DownstreamRoute.RISK_INCREASE)
    if decision.action is not ManageAction.ADD_PARTIAL:
        raise ValueError("build_add_intent requires an ADD_PARTIAL decision")
    if not isinstance(cell_key, CellKey):
        raise ValueError("cell_key must be a CellKey")
    planned_add_leg_id = _text(planned_add_leg_id, "planned_add_leg_id")
    geometry = decision.proposed_geometry
    if geometry is None or geometry.add_band is None:
        raise ValueError("ADD requires proposed_geometry.add_band")
    leg_id = frame.position.leg_id
    low, high = _validate_band(geometry.add_band)
    _aware(created_at, "created_at")
    expires_at = created_at + _ttl(ttl_sec)
    position = frame.position
    # RUNG-STABLE 07 dedup identity (grok S1-1): keyed on the ECONOMIC rung — the position, the
    # scenario rung id, the position version, and the add band — NOT the per-tick decision
    # idempotency_key (which folds the frame_id). So the SAME rung re-assembled on a later tick (same
    # version + band) yields the SAME manage_intent_id, and 07's ledger dedups the double-submit. A
    # moved band, an advanced version, or a different rung still yields a distinct id.
    manage_intent_id = (
        "mngi-"
        + _sha24(
            "|".join(
                (
                    position.position_id,
                    planned_add_leg_id,
                    str(position.position_version),
                    repr(low),
                    repr(high),
                    repr(geometry.take_profit_price),
                    repr(ladder_entry_near_edge),
                )
            )
        )
    )
    intent = ManageIntent(
        manage_intent_id=manage_intent_id,
        payload_digest=_PENDING_DIGEST,
        decision_id=decision.decision_id,
        idempotency_key=decision.idempotency_key,
        position_id=position.position_id,
        position_version=position.position_version,
        scenario_id=position.scenario_id,
        leg_id=leg_id,
        planned_add_leg_id=planned_add_leg_id,
        symbol=position.symbol,
        side=position.side,
        cell_key=cell_key,
        add_band=(low, high),
        created_at=created_at,
        expires_at=expires_at,
        target_near_edge=geometry.take_profit_price,
        ladder_entry_near_edge=ladder_entry_near_edge,
        max_add_quantity=max_add_quantity,
    )
    return replace(intent, payload_digest=manage_intent_payload_digest(intent))


# ===================== REDUCE / PROTECT lane (RISK_REDUCE) ====================


@dataclass(frozen=True)
class BracketSupersede:
    """Declarative bracket reconciliation paired with every risk-reducing directive.

    Execution (42h) cancels the protective legs named by ``scope`` then re-arms protection for
    ``residual_quantity``; ``full_close`` means no re-arm. The residual must match the post-action
    open quantity, otherwise a close-position protective fill trips the exit-tick full-position
    assertion (effect_store.py:2737-2745) and the tick fails closed forever. Enforced at
    construction: a full close leaves zero residual and supersedes all legs; a partial supersede
    leaves a positive residual to re-arm.
    """

    reason: str
    residual_quantity: float
    full_close: bool
    scope: SupersedeScope

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        if not isinstance(self.full_close, bool):
            raise ValueError("full_close must be boolean")
        if not isinstance(self.scope, SupersedeScope):
            raise ValueError("scope must be a SupersedeScope")
        if (
            isinstance(self.residual_quantity, bool)
            or not isinstance(self.residual_quantity, (int, float))
            or not math.isfinite(self.residual_quantity)
            or self.residual_quantity < 0
        ):
            raise ValueError("residual_quantity must be finite and non-negative")
        if self.full_close:
            if self.residual_quantity != 0:
                raise ValueError("full_close supersede leaves no residual to re-arm")
            if self.scope is not SupersedeScope.ALL_PROTECTIVE_LEGS:
                raise ValueError("full_close supersede must cancel all protective legs")
        elif self.residual_quantity <= 0:
            raise ValueError("partial supersede must carry a positive residual to re-arm")


def _validate_directive(approval: ManagementApproval, supersede: BracketSupersede) -> None:
    if not isinstance(approval, ManagementApproval):
        raise ValueError("approval must be a ManagementApproval")
    if not isinstance(supersede, BracketSupersede):
        raise ValueError("supersede must be a BracketSupersede")


@dataclass(frozen=True)
class ReduceDirective:
    """A partial risk-reducing exit approval bound to its bracket reconciliation (co-mandated).

    ``residual_stop_price`` (42j-a PARTIAL∩BE carve-out; born as TP1∩BE — since S3 it serves every
    elected partial) is an OPTIONAL protective stop the app should
    consider when re-arming the residual bracket after the partial: when a PARTIAL_EXIT elect
    co-fires with BREAKEVEN_EARNED (TIGHTEN_STOP, suppressed), the residual should be re-armed
    at the MORE-PROTECTIVE of {recorded bracket stop, this BE candidate} — banking the partial AND
    ratcheting the runner stop to breakeven on ONE tick (removing the 1-tick protection lag). ``None``
    (the default) keeps the pre-carve-out behavior (residual re-armed at the recorded stop only).
    """

    approval: ManagementApproval
    supersede: BracketSupersede
    residual_stop_price: Optional[float] = None

    def __post_init__(self) -> None:
        _validate_directive(self.approval, self.supersede)
        if self.residual_stop_price is not None and (
            isinstance(self.residual_stop_price, bool)
            or not isinstance(self.residual_stop_price, (int, float))
            or not math.isfinite(self.residual_stop_price)
            or self.residual_stop_price <= 0
        ):
            raise ValueError("residual_stop_price must be finite and positive")


@dataclass(frozen=True)
class FlattenDirective:
    """An immediate full-flatten (REDUCE close_position) bound to a full-close supersede."""

    approval: ManagementApproval
    supersede: BracketSupersede

    def __post_init__(self) -> None:
        _validate_directive(self.approval, self.supersede)


@dataclass(frozen=True)
class TightenDirective:
    """A CAS-validated protective re-arm (strictly tighter stop) + stop-leg supersede."""

    approval: ManagementApproval
    supersede: BracketSupersede

    def __post_init__(self) -> None:
        _validate_directive(self.approval, self.supersede)


@dataclass(frozen=True)
class RearmDirective:
    """A protection-debt re-arm (no improvement required, retreat blocked) + stop-leg supersede."""

    approval: ManagementApproval
    supersede: BracketSupersede

    def __post_init__(self) -> None:
        _validate_directive(self.approval, self.supersede)


ManageProtectiveDirective = Union[
    ReduceDirective, FlattenDirective, TightenDirective, RearmDirective
]


@dataclass(frozen=True)
class DirectiveOutcome:
    """Typed assembler result so 42h can journal why a soft (CAS/routing) directive resolved.

    A ``None`` directive is never silent: ``reason`` is one of the module ``REASON_*`` constants
    (``stale_version`` / ``no_improvement`` / ``no_stop_source`` / ...). A present directive is
    always paired with ``reason == "accepted"`` or ``"no_improvement_rearm_proceeded"``.
    """

    directive: Optional[ManageProtectiveDirective]
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        if self.directive is not None and not isinstance(
            self.directive,
            (ReduceDirective, FlattenDirective, TightenDirective, RearmDirective),
        ):
            raise ValueError("directive must be a management directive or None")


def _protect_stop_approval(
    decision: ManageDecision,
    frame: ManageFrame,
    stop_price: float,
    issued_at: datetime,
    expires_at: datetime,
) -> ManagementApproval:
    return ManagementApproval(
        management_approval_id=_approval_id(decision, frame),
        position_ref=_position_ref(frame),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=stop_price,
        take_profit_price=None,
        issued_at=issued_at,
        expires_at=expires_at,
        source_decision_id=decision.decision_id,
    )


def build_reduce_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> ReduceDirective:
    """Assemble the partial risk-reducing directive for a PARTIAL_EXIT decision.

    Reduces the original fraction, or the campaign controller's canonical
    absolute quantity, and re-arms the positive residual. The fraction guard
    applies to fraction proposals; a positive absolute target is preserved.
    Raises on a non-RISK_REDUCE route or any action other than PARTIAL_EXIT.

    TP1∩BE carve-out (42j-a): a PARTIAL_EXIT geometry may ALSO carry a ``stop_price`` — the entry-price
    breakeven candidate (``breakeven_stop`` = entry, no fee buffer) the service computes when
    BREAKEVEN_EARNED co-fires (suppressed). It is passed
    through as ``ReduceDirective.residual_stop_price`` (the exit ``quantity`` still derives from
    ``exit_fraction`` only), so the app re-arms the residual at the more-protective of it and the
    recorded stop. Its finiteness/positivity are validated by ``ProposedGeometry`` upstream.
    """
    _require_route(decision, DownstreamRoute.RISK_REDUCE)
    if decision.action is not ManageAction.PARTIAL_EXIT:
        raise ValueError("build_reduce_directive handles PARTIAL_EXIT only")
    geometry = decision.proposed_geometry
    if geometry is None or geometry.exit_fraction is None:
        raise ValueError("PARTIAL_EXIT requires proposed_geometry.exit_fraction")
    _aware(issued_at, "issued_at")
    expires_at = issued_at + _ttl(ttl_sec)
    position = frame.position
    open_quantity = _open_qty(position)
    quantity = geometry.exit_fraction * open_quantity
    if decision.campaign_plan is not None:
        # The controller already quantized the absolute target delta. Preserve
        # that exact quantity through approval/order; fraction round trips can
        # move even a legal grid value by one representable number.
        canonical = decision.campaign_plan.requested_quantity
        if canonical is None or (decision.position_id, decision.position_version) != (
                position.position_id, position.position_version):
            raise ValueError("campaign partial requires its exact parent and requested quantity")
        if not math.isclose(quantity, canonical, rel_tol=0.0,
                            abs_tol=4 * max(math.ulp(quantity), math.ulp(canonical))):
            raise ValueError("campaign partial geometry differs from its requested quantity")
        quantity = canonical
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("partial exit quantity must be positive")
    residual = open_quantity - quantity
    # Scope note (§3-J, honest bound): this ratio is identically ``1 - exit_fraction``, so it is a
    # guard against an exit_fraction that rounds to a FULL close — NOT against absolute dust. It is
    # scale-free by construction and therefore cannot see that ``open_quantity`` itself has decayed
    # to dust; the 2026-07-20 Zeno incident ran 47 ticks straight through it at a constant residual
    # ratio of 0.517. The absolute bound on a repeated partial belongs to the durable runner floor
    # (``_cap_partial_reduce`` in the app lane), which caps the EPISODE rather than the single tick.
    if residual <= 0 or (decision.campaign_plan is None and residual / open_quantity < DUST_RESIDUAL_FRACTION):
        raise ValueError(
            "partial exit leaves dust residual (full close); use FULL_EXIT / EXIT_ONLY"
        )
    approval = ManagementApproval(
        management_approval_id=_approval_id(decision, frame),
        position_ref=_position_ref(frame),
        action=OrderAction.REDUCE,
        quantity=quantity,
        close_position=False,
        stop_price=None,
        take_profit_price=None,
        issued_at=issued_at,
        expires_at=expires_at,
        source_decision_id=decision.decision_id,
    )
    supersede = BracketSupersede(
        reason="partial reduce residual re-arm",
        residual_quantity=residual,
        full_close=False,
        scope=SupersedeScope.ALL_PROTECTIVE_LEGS,
    )
    return ReduceDirective(
        approval=approval,
        supersede=supersede,
        residual_stop_price=geometry.stop_price,
    )


def _assemble_flatten(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> FlattenDirective:
    _aware(issued_at, "issued_at")
    expires_at = issued_at + _ttl(ttl_sec)
    position = frame.position
    approval = ManagementApproval(
        management_approval_id=_approval_id(decision, frame),
        position_ref=_position_ref(frame),
        action=OrderAction.REDUCE,
        quantity=_open_qty(position),
        close_position=True,
        stop_price=None,
        take_profit_price=None,
        issued_at=issued_at,
        expires_at=expires_at,
        source_decision_id=decision.decision_id,
    )
    supersede = BracketSupersede(
        reason="flatten full close supersede",
        residual_quantity=0.0,
        full_close=True,
        scope=SupersedeScope.ALL_PROTECTIVE_LEGS,
    )
    return FlattenDirective(approval=approval, supersede=supersede)


def build_flatten_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> FlattenDirective:
    """Assemble the immediate full-flatten directive for a FULL_EXIT / EXIT_ONLY decision.

    A market REDUCE close_position for the full open quantity plus a full-close supersede (cancel
    all protective legs, no re-arm). EXIT_ONLY is also an immediate exit — any re-entry (either
    direction) goes through a fresh 03-07 pipeline (Goal.md §1; 자동 reverse 는 2026-07-29 기각). Raises on a non-RISK_REDUCE route or an
    action outside FULL_EXIT / EXIT_ONLY.
    """
    _require_route(decision, DownstreamRoute.RISK_REDUCE)
    if decision.action not in (ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
        raise ValueError("build_flatten_directive handles FULL_EXIT / EXIT_ONLY only")
    return _assemble_flatten(decision, frame, issued_at=issued_at, ttl_sec=ttl_sec)


def build_tighten_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> DirectiveOutcome:
    """Assemble a CAS-validated protective re-arm for a TIGHTEN_STOP decision.

    The version CAS is the single funnel: a stale manager yields ``stale_version`` and a
    non-improving / retreating stop yields ``no_improvement`` — both a ``None`` directive with
    that reason (no bypass around no-retreat). On acceptance the clamped stop must sit on the
    loss side of the mark (F5) or the directive is rejected. First install (no current stop) is
    version-checked then arms the proposed stop directly. Raises on a non-RISK_REDUCE route or a
    non-TIGHTEN action.
    """
    _require_route(decision, DownstreamRoute.RISK_REDUCE)
    if decision.action is not ManageAction.TIGHTEN_STOP:
        raise ValueError("build_tighten_directive handles TIGHTEN_STOP only")
    geometry = decision.proposed_geometry
    if geometry is None or geometry.stop_price is None:
        raise ValueError("tighten requires proposed_geometry.stop_price")
    _aware(issued_at, "issued_at")
    expires_at = issued_at + _ttl(ttl_sec)
    position = frame.position
    proposed = geometry.stop_price
    current = position.current_stop

    if current is not None:
        outcome = apply_stop_update(
            position.side,
            current,
            proposed,
            position_version=position.position_version,
            expected_position_version=decision.position_version,
        )
        if not outcome.accepted:
            return DirectiveOutcome(None, outcome.reason)
        effective = outcome.effective_stop
    else:
        if position.position_version != decision.position_version:
            return DirectiveOutcome(None, REASON_STALE_VERSION)
        effective = proposed
    _require_loss_side(position.side, effective, frame.mark_price)

    approval = _protect_stop_approval(decision, frame, effective, issued_at, expires_at)
    supersede = BracketSupersede(
        reason="tighten stop re-arm",
        residual_quantity=_open_qty(position),
        full_close=False,
        scope=SupersedeScope.STOP_LEG_ONLY,
    )
    return DirectiveOutcome(
        TightenDirective(approval=approval, supersede=supersede), REASON_ACCEPTED
    )


def _assemble_rearm(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> DirectiveOutcome:
    """Core protection re-arm shared by REARM_PROTECTION and PROTECT_OR_EXIT (stop-source branch).

    Stop source priority: proposed geometry stop (blocked on retreat by no-retreat, re-arms even
    when it does not improve) -> the recorded ``current_stop`` (re-armed verbatim) -> neither,
    which is unassemblable (``no_stop_source`` — 42h escalates to a P0 exit). Loss-side sanity is
    applied only to a genuinely new proposed level, never to the recorded protective level (which
    is re-armed as-is during protection-debt recovery).
    """
    _aware(issued_at, "issued_at")
    expires_at = issued_at + _ttl(ttl_sec)
    position = frame.position
    geometry = decision.proposed_geometry
    proposed = geometry.stop_price if geometry is not None else None
    current = position.current_stop

    if position.position_version != decision.position_version:
        return DirectiveOutcome(None, REASON_STALE_VERSION)

    if proposed is not None:
        if current is not None:
            effective = enforce_no_retreat(position.side, current, proposed)
            if effective != current:
                _require_loss_side(position.side, effective, frame.mark_price)
                reason = REASON_ACCEPTED
            else:
                reason = REASON_NO_IMPROVEMENT_REARM_PROCEEDED
        else:
            effective = proposed
            _require_loss_side(position.side, effective, frame.mark_price)
            reason = REASON_ACCEPTED
    elif current is not None:
        effective = current
        reason = REASON_ACCEPTED
    else:
        return DirectiveOutcome(None, REASON_NO_STOP_SOURCE)

    approval = _protect_stop_approval(decision, frame, effective, issued_at, expires_at)
    supersede = BracketSupersede(
        reason="protection re-arm",
        residual_quantity=_open_qty(position),
        full_close=False,
        scope=SupersedeScope.STOP_LEG_ONLY,
    )
    return DirectiveOutcome(RearmDirective(approval=approval, supersede=supersede), reason)


def build_rearm_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> DirectiveOutcome:
    """Assemble a protection-debt re-arm for a REARM_PROTECTION decision (see :func:`_assemble_rearm`).

    Unlike tighten, REARM does not require improvement: PROTECTION_DEBT is "the exchange STOP was
    lost while the logical stop is unchanged", so a same-stop re-arm must proceed
    (``no_improvement_rearm_proceeded``), only a retreat is blocked. Raises on a non-RISK_REDUCE
    route or a non-REARM action.
    """
    _require_route(decision, DownstreamRoute.RISK_REDUCE)
    if decision.action is not ManageAction.REARM_PROTECTION:
        raise ValueError("build_rearm_directive handles REARM_PROTECTION only")
    return _assemble_rearm(decision, frame, issued_at=issued_at, ttl_sec=ttl_sec)


def build_protect_or_exit_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    issued_at: datetime,
    ttl_sec: float,
) -> DirectiveOutcome:
    """Assemble the P0 EXCHANGE_DEGRADED directive for a PROTECT_OR_EXIT decision.

    Deterministic branch: a protective stop source exists (proposed geometry stop or the recorded
    current stop) -> re-arm protection (:func:`_assemble_rearm`); no stop source -> flatten (if
    protection cannot be armed the safe action is to exit). Raises on a non-RISK_REDUCE route or a
    non-PROTECT_OR_EXIT action.
    """
    _require_route(decision, DownstreamRoute.RISK_REDUCE)
    if decision.action is not ManageAction.PROTECT_OR_EXIT:
        raise ValueError("build_protect_or_exit_directive handles PROTECT_OR_EXIT only")
    geometry = decision.proposed_geometry
    has_stop_source = (
        geometry is not None and geometry.stop_price is not None
    ) or frame.position.current_stop is not None
    if has_stop_source:
        return _assemble_rearm(decision, frame, issued_at=issued_at, ttl_sec=ttl_sec)
    flatten = _assemble_flatten(decision, frame, issued_at=issued_at, ttl_sec=ttl_sec)
    return DirectiveOutcome(flatten, REASON_ACCEPTED)


# ===================== CANCEL_RESTING lane (RISK_REDUCE, MF6) =================


@dataclass(frozen=True)
class CancelRestingDirective:
    """Declarative planned-rung retirement — a CANCEL_RESTING decision's downstream payload (42j-b).

    NOT a physical order cancel and NOT a :class:`ManagementApproval`: the 08 lane holds no resting
    physical order for a planned add rung — the rung lives only as a scenario-store ``LegRole.ADD``
    leg. This directive names WHICH rung to retire (``scenario_id`` + ``planned_add_leg_id``); the
    app-layer tick lands it as a durable scenario-store leg CAS to INVALIDATED so a future LADDER can
    never re-arm the rung. It carries the decision provenance (``decision_id`` / ``idempotency_key``)
    for the journal, but no quantity, price, or order — the retirement is a state transition only.

    Distinct from :data:`auto_trade.storage.recovery.RecoveryAction.CANCEL_RISK_INCREASING_RESTING`
    (an account-degradation bulk cancel): this is a per-position thesis-invalidation judgment for one
    planned rung — complementary triggers/scopes, not a dualized SSOT.
    """

    scenario_id: str
    planned_add_leg_id: str
    position_id: str
    decision_id: str
    idempotency_key: str
    reason: str

    def __post_init__(self) -> None:
        for name in (
            "scenario_id",
            "planned_add_leg_id",
            "position_id",
            "decision_id",
            "idempotency_key",
            "reason",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))


def build_cancel_resting_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    planned_add_leg_id: str,
    reason: str,
) -> CancelRestingDirective:
    """Assemble the planned-rung retirement directive for a CANCEL_RESTING decision (42j-b).

    Raises on a non-RISK_REDUCE route, a non-CANCEL_RESTING action, or an empty
    ``planned_add_leg_id``. The scenario/position identity is read from the frame's position snapshot
    (the retirement targets that position's scenario). The directive is quantity-/price-free — the
    app lands it as a durable scenario-store leg CAS, never an order.
    """
    _require_route(decision, DownstreamRoute.RISK_REDUCE)
    if decision.action is not ManageAction.CANCEL_RESTING:
        raise ValueError("build_cancel_resting_directive handles CANCEL_RESTING only")
    planned_add_leg_id = _text(planned_add_leg_id, "planned_add_leg_id")
    position = frame.position
    return CancelRestingDirective(
        scenario_id=position.scenario_id,
        planned_add_leg_id=planned_add_leg_id,
        position_id=position.position_id,
        decision_id=decision.decision_id,
        idempotency_key=decision.idempotency_key,
        reason=reason,
    )


__all__ = [
    "DUST_RESIDUAL_FRACTION",
    "REASON_ACCEPTED",
    "REASON_NO_IMPROVEMENT",
    "REASON_NO_IMPROVEMENT_REARM_PROCEEDED",
    "REASON_NO_STOP_SOURCE",
    "REASON_STALE_VERSION",
    "BracketSupersede",
    "CancelRestingDirective",
    "DirectiveOutcome",
    "FlattenDirective",
    "ManageIntent",
    "ManageProtectiveDirective",
    "RearmDirective",
    "ReduceDirective",
    "SupersedeScope",
    "TightenDirective",
    "build_add_intent",
    "build_cancel_resting_directive",
    "canonical_add_intent_payload",
    "manage_intent_payload_digest",
    "build_flatten_directive",
    "build_protect_or_exit_directive",
    "build_rearm_directive",
    "build_reduce_directive",
    "build_tighten_directive",
]
