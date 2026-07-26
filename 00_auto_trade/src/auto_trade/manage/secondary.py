"""Pure secondary-signal resolver: current position × FRESH scenario -> relation + SAME support.

P2-M6 contract 1-2 (``01_flow_V3/08_manage/plan.md``). While a position is open the scanner keeps
producing scenarios for the same universe. Before this module the manage tick could not *see* them,
so ``SECONDARY_SIGNAL_SUPPORTS`` (Goal §3 #20, ``priority.py`` P5 ``HOLD_OR_ADD``) had a policy row
and no producer. This is that producer, and it is deliberately ONE resolver for all three relations
so the same read can never be classified two ways by two call sites (§3-J dualization guard):

* :data:`SecondaryRelation.SAME` — same symbol, same side. The ONLY relation that emits a fact
  (``SECONDARY_SIGNAL_SUPPORTS``, whose conservative base action is HOLD and whose conviction
  alternate is a planned ADD): a fresh independent signal agreeing with a live position is
  *support*, so at most it upgrades the P5 add lane. It never touches protection or exits.
* :data:`SecondaryRelation.OPPOSITE` — same symbol, opposite side. Emits NOTHING here. An opposite
  signal is a REVERSE candidate, owned end-to-end by :mod:`auto_trade.manage.reverse`
  (terminal-proof lifecycle), because an opposite entry may not exist until the current position is
  provably flat. Emitting any 08 fact for it would smuggle a hedge into the support lane.
* :data:`SecondaryRelation.CORRELATED` — a DIFFERENT symbol in the SAME correlation cluster. Emits
  NOTHING here: cross-symbol exposure is 06's portfolio/cluster budget (``risk/sizing.py`` cluster
  caps), not an 08 per-position action. It is classified so the journal can attribute "this tick saw
  a correlated signal" and so a future consumer has one place to read the relation from.

Anything else (a different symbol in a different cluster, or a symbol with no cluster mapping) is
``None`` — **unrelated / unevaluable, never fabricated**. An unmapped symbol is NOT silently declared
correlated (결측 = 발화 없음).

## Freshness / dedup / provenance (contract 1: "evidence digest·freshness·dedup 보존")

No new time threshold is invented here. The gates are structural:

1. **PIT** — ``read.available_at <= frame.observed_at``. A read that became available after this
   frame's observation instant is a lookahead and is dropped.
2. **Not the birth scenario** — a *secondary* signal is by definition a DIFFERENT scenario id than
   the one that opened the position; re-reading the position's own birth scenario is not support.
3. **Dedup** — one fact per distinct ``evidence_digest`` (the scan re-emits the same read across
   ticks / ids), and a scenario whose secondary rung is already in the caller's durable consumed set
   never re-fires.
4. **One fact per tick** — the lattice takes one action per tick, so the freshest (latest
   ``available_at``, ``scenario_id`` as the deterministic tiebreak) surviving read wins.

The observed age is carried into ``evidence_refs`` (``age_seconds:…``) so freshness is *preserved as
evidence* rather than collapsed into a boolean.

## Secondary add geometry + leg ownership (contract 2)

The secondary add band is the **fresh scenario's own declared entry band**, clipped to the side of
the parent position's current protective stop. It is NOT the parent's ladder rung (that rung is an
adverse-selected pullback plan owned by ``adds.py``) and NOT the pyramid swing band — reusing either
would be exactly the "기존 ladder geometry를 증거 없이 재사용" the contract forbids. The clip exists
because a band reaching through the parent's stop would place the rung already past it, the geometry
06's F3 ``add_band_crosses_stop`` denies (``risk/management.py:221``;
``service._tighten_invades_add_band`` mirrors it), so the producer fails closed instead of assembling
an intent 06 must reject.

DELIBERATE BOUNDARY — the band is NOT additionally clipped at the mark. A secondary scenario may
legitimately declare a zone above (LONG) the current mark, and whether filling there is economic for
the ALREADY-OPEN position is a blended-average question this pure producer cannot answer: 06's
``evaluate_management_intent`` (``risk/management.py:93``) prices the conservative band edge against
the blended average, the fee floor and the liquidation buffer and denies an adverse rung. Clipping
here too would fork that judgment into two places (§3-J), so the geometry states the *secondary
signal's* zone and 06 remains the single economic gate.

Leg ownership is its own namespace, ``secondary:<scenario_id>`` — disjoint from ladder leg ids and
from the ``pyramid:<scenario>:<n>`` unit sequence. That gives each secondary signal exactly ONE add
(its scenario id IS its dedup identity) and keeps 06's ``leg_already_consumed`` idempotency intact
without a new counter or a new dial.

No I/O, no env, no order construction, no quantity: this module produces a relation, a
``SituationFact``, a band, and a :class:`~auto_trade.manage.adds.PlannedAddLeg` permission. Sizing
stays in 06 and mutation in 07.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Iterable, Mapping, Optional, Tuple

from auto_trade.manage.adds import PlannedAddLeg
from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.strategy.models import Side

#: Leg-id namespace for a secondary-signal add. Disjoint from ``adds.PYRAMID_LEG_PREFIX`` and from
#: scenario-planned ladder leg ids, so the three add families can never consume each other's rung.
SECONDARY_LEG_PREFIX = "secondary"


class SecondaryRelation(str, Enum):
    """How a fresh scenario relates to the open position (see module docstring)."""

    SAME = "same"
    OPPOSITE = "opposite"
    CORRELATED = "correlated"


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_positive(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


@dataclass(frozen=True)
class FreshScenarioRead:
    """An immutable projection of one fresh 04 ``ScenarioCandidate``, read once per manage tick.

    The app layer assembles these from the scenario store (the same live, unreaped candidates the
    entry lane sees) and hands the already-read scalars in — assembly is pure here, exactly like
    :class:`~auto_trade.manage.ports.ManageFrame` (no I/O in 08).

    * ``available_at`` — the POINT-IN-TIME instant this scenario became readable (its availability
      clock, not its event clock). The producer's PIT gate compares it to the frame instant.
    * ``entry_band`` — the scenario's own declared ``(low, high)`` entry zone. The secondary add
      geometry is derived from THIS, never from the parent position's plan.
    * ``invalidation_price`` — the scenario's declared invalidation boundary. Validated to sit on the
      loss side of its entry band, so a malformed candidate cannot invert a side comparison
      downstream (the same discipline ``PositionSnapshot`` applies to TP1 / liquidation guard).
    * ``evidence_digest`` — the candidate's input digest: the dedup + provenance identity that is
      journaled with the fact.
    """

    scenario_id: str
    strategy_id: str
    symbol: str
    side: Side
    available_at: datetime
    entry_band: Tuple[float, float]
    invalidation_price: float
    evidence_digest: str

    def __post_init__(self) -> None:
        for name in ("scenario_id", "strategy_id", "evidence_digest"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        symbol = self.symbol.strip().upper() if isinstance(self.symbol, str) else ""
        if not symbol:
            raise ValueError("symbol must be non-empty")
        object.__setattr__(self, "symbol", symbol)
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        _require_aware(self.available_at, "available_at")
        band = self.entry_band
        if not isinstance(band, tuple) or len(band) != 2:
            raise ValueError("entry_band must be a (low, high) tuple")
        low = _require_positive(band[0], "entry_band low")
        high = _require_positive(band[1], "entry_band high")
        if not low < high:
            raise ValueError("entry_band low must be below high")
        object.__setattr__(self, "entry_band", (low, high))
        boundary = _require_positive(self.invalidation_price, "invalidation_price")
        loss_side_ok = boundary < low if self.side is Side.LONG else boundary > high
        if not loss_side_ok:
            raise ValueError(
                "invalidation_price must sit on the loss side of the entry band"
            )
        object.__setattr__(self, "invalidation_price", boundary)


def classify_secondary_relation(
    position: PositionSnapshot,
    read: FreshScenarioRead,
    *,
    correlation_clusters: Mapping[str, str],
) -> Optional[SecondaryRelation]:
    """The single relation between an open position and one fresh scenario, or ``None``.

    ``None`` = unrelated or unevaluable: a different symbol whose cluster differs, or whose cluster
    (either side) is not mapped. An unmapped symbol is never promoted to CORRELATED — fabricating a
    correlation would let an unrelated market's signal reach this position's add lane.

    The symbol axis is checked before the side axis, so CORRELATED is a *symbol* verdict and carries
    no side semantics (a correlated read of either side classifies the same). That is deliberate:
    cross-symbol exposure is 06's cluster budget, and encoding a side here would invite a caller to
    read it as directional support.
    """
    if not isinstance(position, PositionSnapshot):
        raise ValueError("position must be a PositionSnapshot")
    if not isinstance(read, FreshScenarioRead):
        raise ValueError("read must be a FreshScenarioRead")
    if read.symbol == position.symbol:
        return (
            SecondaryRelation.SAME
            if read.side is position.side
            else SecondaryRelation.OPPOSITE
        )
    position_cluster = correlation_clusters.get(position.symbol)
    read_cluster = correlation_clusters.get(read.symbol)
    if position_cluster is None or read_cluster is None:
        return None  # unmapped -> unevaluable, never fabricated
    if position_cluster == read_cluster:
        return SecondaryRelation.CORRELATED
    return None


def secondary_rung_id(scenario_id: str) -> str:
    """``secondary:<scenario_id>`` — the durable consumption identity of a secondary add."""
    scenario_id = scenario_id.strip()
    if not scenario_id:
        raise ValueError("scenario_id must be non-empty")
    return f"{SECONDARY_LEG_PREFIX}:{scenario_id}"


def _eligible_same_reads(
    frame: ManageFrame,
    reads: Iterable[FreshScenarioRead],
    *,
    correlation_clusters: Mapping[str, str],
    consumed_secondary_ids: frozenset[str],
) -> Tuple[FreshScenarioRead, ...]:
    """SAME-relation reads surviving the PIT / birth / dedup gates, freshest first (deterministic)."""
    position = frame.position
    surviving: list[FreshScenarioRead] = []
    seen_digests: set[str] = set()
    for read in reads:
        if (
            classify_secondary_relation(
                position, read, correlation_clusters=correlation_clusters
            )
            is not SecondaryRelation.SAME
        ):
            continue
        if read.available_at > frame.observed_at:
            continue  # lookahead: not readable at this frame
        if read.scenario_id == position.scenario_id:
            continue  # the position's own birth thesis is not a SECONDARY signal
        if secondary_rung_id(read.scenario_id) in consumed_secondary_ids:
            continue  # this secondary signal already spent its single add
        if read.evidence_digest in seen_digests:
            continue  # one fact per distinct piece of evidence
        seen_digests.add(read.evidence_digest)
        surviving.append(read)
    # Freshest first; ``scenario_id`` breaks an exact-instant tie so the election is deterministic
    # across dict/scan ordering (the same discipline the priority resolver's tiebreak uses).
    surviving.sort(key=lambda item: (item.available_at, item.scenario_id), reverse=True)
    return tuple(surviving)


def elect_secondary_read(
    frame: ManageFrame,
    reads: Iterable[FreshScenarioRead],
    *,
    correlation_clusters: Mapping[str, str],
    consumed_secondary_ids: frozenset[str],
) -> Optional[FreshScenarioRead]:
    """The single SAME-relation read this tick supports on, or ``None``.

    The ELECTION SSOT. The manage service needs the elected read twice — once for the situation fact
    and once for the add geometry / leg permission — and re-deriving it at the second call site would
    be exactly the kind of duplicated selection that lets a fact and its geometry disagree (§3-J). So
    the election is this function, and :func:`classify_secondary_situations` is its fact projection.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(consumed_secondary_ids, frozenset):
        raise ValueError("consumed_secondary_ids must be a frozenset")
    eligible = _eligible_same_reads(
        frame,
        reads,
        correlation_clusters=correlation_clusters,
        consumed_secondary_ids=consumed_secondary_ids,
    )
    return eligible[0] if eligible else None


def secondary_support_fact(
    frame: ManageFrame, read: FreshScenarioRead
) -> SituationFact:
    """The ``SECONDARY_SIGNAL_SUPPORTS`` fact for an already-ELECTED read (pure projection)."""
    age_seconds = (frame.observed_at - read.available_at).total_seconds()
    return SituationFact(
        situation=Situation.SECONDARY_SIGNAL_SUPPORTS,
        observed_at=frame.observed_at,
        evidence_refs=(
            f"frame:{frame.frame_id}",
            f"secondary_scenario:{read.scenario_id}",
            f"secondary_strategy:{read.strategy_id}",
            f"evidence_digest:{read.evidence_digest}",
            f"relation:{SecondaryRelation.SAME.value}",
            f"age_seconds:{age_seconds}",
            f"entry_band:({read.entry_band[0]},{read.entry_band[1]})",
        ),
    )


def classify_secondary_situations(
    frame: ManageFrame,
    *,
    reads: Iterable[FreshScenarioRead],
    correlation_clusters: Mapping[str, str],
    consumed_secondary_ids: frozenset[str],
) -> Tuple[SituationFact, ...]:
    """Emit 0-or-1 ``SECONDARY_SIGNAL_SUPPORTS`` for this tick (pure, SAME relation only).

    OPPOSITE and CORRELATED reads produce NO fact (see module docstring — reverse is
    :mod:`auto_trade.manage.reverse`'s lifecycle, correlation is 06's budget). At most one fact is
    emitted because the lattice elects one action per tick; the freshest surviving read wins and its
    identity, evidence digest, relation and observed age are journaled on ``evidence_refs``.

    The fact's base action is HOLD (``priority._POLICY``), so on its own it changes nothing: it only
    becomes an ADD when conviction permits the P5 alternate AND the add lane's own preconditions
    (planned permission, band, thesis intact, dynamic favorability) hold. A support signal can
    therefore never *by itself* increase exposure.
    """
    elected = elect_secondary_read(
        frame,
        reads,
        correlation_clusters=correlation_clusters,
        consumed_secondary_ids=consumed_secondary_ids,
    )
    return () if elected is None else (secondary_support_fact(frame, elected),)


def _require_same_symbol_side(frame: ManageFrame, read: FreshScenarioRead) -> None:
    position = frame.position
    if read.symbol != position.symbol:
        raise ValueError("secondary geometry requires a same-symbol read")
    if read.side is not position.side:
        raise ValueError("secondary geometry requires a same-side read")


def secondary_add_band(
    frame: ManageFrame, read: FreshScenarioRead
) -> Optional[Tuple[float, float]]:
    """The secondary add band = the fresh scenario's own entry band, clipped at the parent stop.

    LONG: the band floor is raised to just inside the parent's ``current_stop`` (a rung below the
    stop is already stopped out); SHORT mirrors with the ceiling. Returns ``None`` when the clip
    leaves nothing (the whole declared band sits past the stop) or when the parent carries no known
    stop — 결측 = 발화 없음, a risk increase is never assembled on an unprovable protective geometry.

    Raises on a cross-symbol / opposite-side read: those relations have no add geometry at all
    (CORRELATED is 06's budget, OPPOSITE is the reverse lifecycle), so reaching here with one is a
    wiring defect and must fail loudly rather than produce a plausible band.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(read, FreshScenarioRead):
        raise ValueError("read must be a FreshScenarioRead")
    _require_same_symbol_side(frame, read)
    stop = frame.position.current_stop
    if stop is None:
        return None
    low, high = read.entry_band
    if frame.position.side is Side.LONG:
        floor = math.nextafter(stop, math.inf)
        low = max(low, floor)
    else:
        ceiling = math.nextafter(stop, 0.0)
        high = min(high, ceiling)
    if not (math.isfinite(low) and math.isfinite(high) and 0 < low < high):
        return None
    return (float(low), float(high))


def secondary_permission(
    frame: ManageFrame,
    read: FreshScenarioRead,
    *,
    consumed_rung_ids: frozenset[str],
) -> Optional[PlannedAddLeg]:
    """The secondary signal's single unconsumed add permission, or ``None``.

    Leg ownership: ``secondary:<scenario_id>``. Because the scenario id IS the identity, one
    secondary signal grants at most one add — no counter, no dial, and 06's
    ``leg_already_consumed`` idempotency keeps a re-fire of the same rung blocked. ``None`` when the
    rung is already durably consumed or when :func:`secondary_add_band` cannot prove a band.

    The permission carries the SECONDARY band (contract 2), so every downstream consumer (the add
    assembler, 06's blended re-check, 07) prices the secondary geometry and never the parent's
    ladder rung. ``target_near_edge`` / ``ladder_entry_near_edge`` stay ``None``: this is not a
    fee-covered ladder rung, so it must not claim a ladder's marginal-fee proof — its economics are
    re-derived by 06 on the blended position, exactly like a permission-only pyramid unit.
    """
    if not isinstance(consumed_rung_ids, frozenset):
        raise ValueError("consumed_rung_ids must be a frozenset")
    rung_id = secondary_rung_id(read.scenario_id)
    if rung_id in consumed_rung_ids:
        return None
    band = secondary_add_band(frame, read)
    if band is None:
        return None
    return PlannedAddLeg(leg_id=rung_id, band=band)


__all__ = [
    "SECONDARY_LEG_PREFIX",
    "FreshScenarioRead",
    "SecondaryRelation",
    "classify_secondary_relation",
    "classify_secondary_situations",
    "elect_secondary_read",
    "secondary_add_band",
    "secondary_permission",
    "secondary_support_fact",
    "secondary_rung_id",
]
