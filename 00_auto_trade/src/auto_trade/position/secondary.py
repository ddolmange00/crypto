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
  signal is an OPPOSITE-side observation only — 자동 reverse 는 2026-07-29 기각·철거되어,
  반대 방향 재진입은 항상 신규 03-07 파이프라인 판단이다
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

BAND vs MARK (ADD-1 S2 — this boundary MOVED; the pre-ADD-1 text said the opposite). The band is
still not *clipped* at the mark, but the permission now REFUSES a band that is not a pullback zone
relative to the mark (``adds._is_pullback_band`` against ``frame.mark_price``). The retired reasoning
was "06 prices the conservative edge against the blended average, so let it decide" — measurably
wrong in the direction that mattered: 06's two add fee-floor gates were BOTH inert for this family
(see S3 below), so nothing downstream actually judged an upward chase. Zone quality is a TRIGGER
property, and the trigger is this module's job; 06 remains the single ECONOMIC gate (blended average,
liquidation buffer, sizing) and now finally receives an objective to price.

B6 F-2 (2026-09-03) completes that boundary: the pullback test is ONE-SIDED (LONG ``band_low <= mark``)
and this family's fill is a MARKET order at the mark, so the far side was unbounded — a dip that
confirmed and then ran away was chased. :func:`_chase_beyond_band` pins the mark to within
``AddConfig.secondary_max_chase_band_widths`` band widths of the rung; the fill-time risk-drift
ceiling (1.8x) stays the backstop it always was, not the location rule.

Leg ownership is its own namespace, ``secondary:<scenario_id>`` — disjoint from ladder leg ids and
from the ``pyramid:<scenario>:<n>`` unit sequence, keeping 06's ``leg_already_consumed`` idempotency
intact.

## ADD-1 (2026-07-27) — the discipline profile this family was missing entirely

The other two add families each reference a PLAN; this one referenced only "a fresh same-side
scenario exists". Measured consequence in the durable ledger (``execution_order_facts`` action='add',
filled): ONE DOGE position absorbed 15 secondary adds and two ETH positions 10 each — notionals down
to $0.003 — while the pyramid family sat at its cap of 3. Four bounds, all reusing existing assets:

1. **Per-POSITION unit cap** (:func:`secondary_add_cap_reached`). "One add per secondary SIGNAL" is a
   per-signal dedup, not a bound on the position: the scanner mints a new scenario id every scan
   (``scenario/materializer`` folds the frame id into the digest), so every fresh id arrived with its
   own untouched permission and the tick-local ``seen_digests`` dedup had no memory across ticks. The
   count is read off the SAME durable consumed-rung set the pyramid counts
   (``EffectStore.filled_add_rung_ids``, scoped to one position) — no new state, survives a restart.
   Value = ``AddConfig.secondary_max_adds_per_position`` (same Turtle 4-unit basis as
   ``pyramid_max_adds``).
2. **Trigger quality** — a confirmed dip-hold-resume (``adds._ladder_dip_hold_resume``: a dip into
   the band somewhere inside the confirmation window, no adverse close past it, and a
   thesis-direction last bar) plus the pullback-zone test above. ``adds``'s own rule ("a bare touch
   never fires", 대표님 2026-07-17) now applies here too. M2-1 (2026-09-03) widened that predicate
   from one bar to ``AddConfig.add_confirm_window_bars`` — see its docstring for the measured
   4,352-signals-to-1-fill funnel the single-bar needle produced.
3. **Fee-provable objective** — the fresh scenario's own ``target_near_edge`` travels on the
   permission so 06's ``target_reward_under_fee_floor`` finally prices this family (see the field's
   note on :class:`FreshScenarioRead`). No target = no add.
4. **Frame latch** — the app's per-(position, frame) latch, generalized from the pyramid's, bounds
   the CHAIN inside one frozen observation window (``app/manage_execution._add_frame_latch``).

No I/O, no env, no order construction, no quantity: this module produces a relation, a
``SituationFact``, a band, and a :class:`~auto_trade.position.adds.PlannedAddLeg` permission. Sizing
stays in 06 and mutation in 07.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Iterable, Mapping, Optional, Sequence, Tuple

# Same-layer reuse of the ADD trigger-quality predicates (ADD-1 S2). They are module-private in
# ``adds`` because they are that module's own vocabulary, and importing them rather than restating
# them is deliberate: a second "is this a confirmed pullback resume?" implementation is exactly the
# dualization that let this lane fire on a bare level touch (the discipline ``adds`` documents as
# "터치≠확정" was never applied here). Precedent: ``adds`` itself imports ``soft_facts._finite``.
from auto_trade.position.adds import (
    AddConfig,
    PlannedAddLeg,
    SECONDARY_LEG_PREFIX,
    _is_pullback_band,
    _ladder_dip_hold_resume,
    family_units_on,
)
from auto_trade.position.charter import effective_add_unit_budget
from auto_trade.position.models import Situation, SituationFact
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.setup.models import ThesisKind
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side

#: Leg-id namespace for a secondary-signal add. Disjoint from ``adds.PYRAMID_LEG_PREFIX`` and from
#: scenario-planned ladder leg ids, so the three add families can never consume each other's rung.
#: S5: the constant moved to ``manage/adds.py`` (the unified family budget counts both namespaces
#: there); re-exported here — its historical home — so every existing importer keeps working.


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
    :class:`~auto_trade.position.ports.ManageFrame` (no I/O in 08).

    * ``available_at`` — the POINT-IN-TIME instant this scenario became readable (its availability
      clock, not its event clock). The producer's PIT gate compares it to the frame instant.
    * ``entry_band`` — the scenario's own declared ``(low, high)`` entry zone. The secondary add
      geometry is derived from THIS, never from the parent position's plan.
    * ``invalidation_price`` — the scenario's declared invalidation boundary. Validated to sit on the
      loss side of its entry band, so a malformed candidate cannot invert a side comparison
      downstream (the same discipline ``PositionSnapshot`` applies to TP1 / liquidation guard).
    * ``evidence_digest`` — the candidate's input digest: the dedup + provenance identity that is
      journaled with the fact.
    * ``target_near_edge`` (ADD-1 S3) — the FRESH scenario's OWN reward coordinate, reduced to the
      band edge nearest entry (LONG low / SHORT high), i.e. the objective that scenario itself
      planned. It is what makes the secondary add economically provable: 06's
      ``target_reward_under_fee_floor`` gate prices exactly this coordinate against the adverse fill,
      and before ADD-1 the permission passed a hard-coded ``None``, so BOTH of 06's add fee-floor
      gates were skipped (LADDER cleared two, PYRAMID one, SECONDARY zero). ``None`` is accepted by
      the type (an older projection, a candidate with no declared target) but :func:`
      secondary_permission` then REFUSES the add — a scale-in with no provable objective is the
      "계획 없이 막 한다" case this closes, so the missing-data direction is fail-closed.
    """

    scenario_id: str
    strategy_id: str
    symbol: str
    side: Side
    available_at: datetime
    entry_band: Tuple[float, float]
    invalidation_price: float
    evidence_digest: str
    target_near_edge: Optional[float] = None
    #: The regime the candidate was MINTED under (``charter_spec.birth_regime`` — quant REFUTE
    #: S2-1: the arrival's OWN regime is the λ̂ numerator's true twin; stamping the RECORDING
    #: tick's regime let a birth-tick backfill retro-label a whole window with one regime).
    #: ``None`` = legacy candidate without a spec — a conditioned census abstains on such rows.
    regime: Optional[str] = None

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
        if self.regime is not None and (
            not isinstance(self.regime, str) or not self.regime.strip()
        ):
            raise ValueError("regime must be a non-empty string or None")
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
        target = self.target_near_edge
        if target is not None:
            target = _require_positive(target, "target_near_edge")
            # The objective must sit on the GAIN side of the declared entry band, the same shape
            # ``ManageIntent`` validates downstream (LONG target > band high / SHORT target < band
            # low). Rejecting it here means a malformed candidate is SKIPPED by the projection (which
            # already catches ValueError per candidate) instead of raising out of the add assembler.
            gain_side_ok = target > high if self.side is Side.LONG else target < low
            if not gain_side_ok:
                raise ValueError(
                    "target_near_edge must sit on the gain side of the entry band"
                )
            object.__setattr__(self, "target_near_edge", target)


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


def evaluate_secondary_situations(
    frame: ManageFrame,
    *,
    reads: Iterable[FreshScenarioRead],
    correlation_clusters: Mapping[str, str],
    consumed_secondary_ids: frozenset[str],
) -> ProducerEvaluationBatchV1:
    """Emit 0-or-1 ``SECONDARY_SIGNAL_SUPPORTS`` for this tick (pure, SAME relation only).

    OPPOSITE and CORRELATED reads produce NO fact (see module docstring — reverse is
    별도 신규 진입 판단 소관 — 자동 reverse 철거, correlation is 06's budget). At most one fact is
    emitted because the lattice elects one action per tick; the freshest surviving read wins and its
    identity, evidence digest, relation and observed age are journaled on ``evidence_refs``.

    The fact's base action is HOLD (``priority._POLICY``), so on its own it changes nothing: it only
    becomes an ADD when conviction permits the P5 alternate AND the add lane's own preconditions
    (planned permission, band, thesis intact, dynamic favorability) hold. A support signal can
    therefore never *by itself* increase exposure.
    """
    resolved_reads = tuple(reads)
    elected = elect_secondary_read(
        frame,
        resolved_reads,
        correlation_clusters=correlation_clusters,
        consumed_secondary_ids=consumed_secondary_ids,
    )
    fact = None if elected is None else secondary_support_fact(frame, elected)
    # ``reads`` is the complete already-materialized scenario projection.  Empty means measured
    # absence, not an unavailable source; the scenario-map producer owns source failures.
    state = PredicateState.FIRED if fact is not None else PredicateState.NOT_FIRED
    return build_producer_batch(
        producer_id="manage.secondary",
        producer_version="secondary.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "reads": resolved_reads,
            "correlation_clusters": correlation_clusters,
            "consumed_secondary_ids": consumed_secondary_ids,
        },
        rows=((
            "secondary_signal_supports",
            Situation.SECONDARY_SIGNAL_SUPPORTS,
            state,
            "same_side_secondary_elected"
            if fact is not None
            else "no_eligible_same_side_secondary",
            () if fact is None else fact.evidence_refs,
        ),),
    )


def classify_secondary_situations(
    frame: ManageFrame,
    *,
    reads: Iterable[FreshScenarioRead],
    correlation_clusters: Mapping[str, str],
    consumed_secondary_ids: frozenset[str],
) -> Tuple[SituationFact, ...]:
    return evaluate_secondary_situations(
        frame,
        reads=reads,
        correlation_clusters=correlation_clusters,
        consumed_secondary_ids=consumed_secondary_ids,
    ).facts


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


def _chase_beyond_band(
    side: Side, band: Tuple[float, float], mark: float, config: AddConfig
) -> bool:
    """Has the mark run more than ``N`` band widths past the rung's near edge? (B6 F-2)

    The SECONDARY add FILLS AT THE MARK (a market order — ``app/manage_execution._fill_add`` hands
    ``reference_price=mark`` to ``simulate_aggressive_fill``), unlike the LADDER lane whose rung is the
    fill coordinate. Its only location test was :func:`~auto_trade.position.adds._is_pullback_band`, a
    one-sided inequality with NO distance limit, so a dip that confirmed inside the window and then ran
    away was chased at whatever price the tape reached — bounded only by the fill-time risk-drift
    ceiling (1.8x), which prices RISK, not location.

    The pin: ``LONG mark <= band_high + N·W`` / ``SHORT mark >= band_low − N·W`` where ``W`` is the
    band width and ``N`` = ``AddConfig.secondary_max_chase_band_widths``. A degenerate band (non-finite
    / non-positive width) fails CLOSED (treated as a chase) — the same 결측=발화 없음 direction the rest
    of this module takes.
    """
    low, high = band
    width = high - low
    if not (math.isfinite(width) and width > 0) or not math.isfinite(mark):
        return True  # unmeasurable geometry -> refuse the risk increase (fail-closed)
    allowance = float(config.secondary_max_chase_band_widths) * width
    if side is Side.LONG:
        return mark > high + allowance
    return mark < low - allowance


def secondary_chase_beyond_band(
    frame: ManageFrame, read: FreshScenarioRead, *, config: AddConfig
) -> bool:
    """Would :func:`secondary_permission` refuse THIS read as a chase? (journal reason SSOT)

    The manage service journals a distinct reason for the chase refusal, and asking the permission's
    own predicate here (rather than restating the comparison at the journal site) is what keeps the
    refusal and its reason from disagreeing (§3-J — the same discipline
    :func:`secondary_add_cap_reached` follows for the cap). ``False`` when the band itself cannot be
    proven: that is a DIFFERENT refusal (no band), and mislabeling it as a chase would corrupt the
    census this reason exists to feed.
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    band = secondary_add_band(frame, read)
    if band is None:
        return False
    return _chase_beyond_band(frame.position.side, band, frame.mark_price, config)


def secondary_units_on(consumed_rung_ids: frozenset[str]) -> int:
    """How many SECONDARY adds this position has durably filled (the unit count, ADD-1).

    Counts the ``secondary:`` namespace inside the caller's per-position consumed-rung set
    (``EffectStore.filled_add_rung_ids``, keyed on scenario/leg/symbol/side). Ladder rungs and
    ``pyramid:`` units live in other namespaces and are not counted here — each family owns its own
    cap.
    """
    if not isinstance(consumed_rung_ids, frozenset):
        raise ValueError("consumed_rung_ids must be a frozenset")
    prefix = f"{SECONDARY_LEG_PREFIX}:"
    return sum(1 for rung in consumed_rung_ids if rung.startswith(prefix))


def secondary_add_cap_reached(
    consumed_rung_ids: frozenset[str],
    config: AddConfig,
    *,
    unit_budget: Optional[int] = None,
) -> bool:
    """Whether this position already spent its secondary unit budget (ADD-1 cap SSOT).

    ONE decision function with two consumers: :func:`secondary_permission` refuses the permission
    with it, and the manage service reads it to journal the DISTINCT
    ``secondary_add_cap_reached`` reason instead of the generic "no permission" (a silent cap would be
    indistinguishable from a missing band). Re-deriving the comparison at the journal site would be
    exactly the kind of duplicated judgment that lets the reason and the refusal disagree (§3-J).
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    if secondary_units_on(consumed_rung_ids) >= config.secondary_max_adds_per_position:
        # The per-family operator dial ALWAYS binds (quant REFUTE S2-3 — FIX-1; see the pyramid
        # twin in adds.pyramid_permission). At the defaults the unified budget is the stricter bound.
        return True
    if unit_budget is not None:
        # S5 (F5 판정 1): the charter's UNIFIED pyramid+secondary budget — one pool, both families.
        return family_units_on(consumed_rung_ids) >= unit_budget
    return False


def secondary_permission(
    frame: ManageFrame,
    read: FreshScenarioRead,
    *,
    consumed_rung_ids: frozenset[str],
    config: AddConfig,
    candles: Sequence[CandleBar] = (),
) -> Optional[PlannedAddLeg]:
    """The secondary signal's add permission, or ``None`` — the ADD-1 discipline gate for this family.

    Refuses (in order, all fail-closed) when:

    1. the POSITION has spent its secondary unit budget (:func:`secondary_add_cap_reached`);
    2. this signal's own rung is already durably consumed (unchanged idempotency);
    3. :func:`secondary_add_band` cannot prove a band against the parent stop;
    4. the band is not a PULLBACK zone relative to the mark (``adds._is_pullback_band``) — a rung
       beyond the mark in the gain direction is a chase, not a scale-in — or the mark has run more
       than ``config.secondary_max_chase_band_widths`` band widths PAST the rung (:func:
       `_chase_beyond_band`, B6 F-2): this family fills at the market mark, so the one-sided pullback
       test alone left the fill coordinate unbounded on the far side;
    5. the last ``config.add_confirm_window_bars`` CLOSED bars do not confirm a dip-hold-resume
       against that band (``adds._ladder_dip_hold_resume`` — a dip into the rung somewhere in the
       window, no adverse close past it, and a thesis-direction last bar) — 터치≠확정, and with no
       closed bar at all there is nothing to confirm, so an empty ``candles`` refuses;
    6. the fresh scenario declares no reward objective (``read.target_near_edge is None``) — an add
       with no provable target cannot be priced against the fee floor at all.

    On success the permission carries the SECONDARY band (contract 2) AND that objective, so every
    downstream consumer (the add assembler, 06's blended re-check, 07) prices the secondary geometry
    and 06's ``target_reward_under_fee_floor`` gate is finally live for this family.
    ``ladder_entry_near_edge`` stays ``None`` deliberately: that coordinate is a LADDER birth-plan
    edge (it drives ``add_rung_reward_under_fee_floor``, a pullback-rung-vs-LEG1 test), and this rung
    has no LEG1 of its own — claiming one would be a fabricated proof, not a stricter gate.
    """
    # S5 (F5 판정 3, 선언 승격): MR 은 불타기 없음 — the pyramid family already refuses MEAN_REVERSION
    # (``_planned_add_leg`` thesis gate); the secondary family lacked the same discipline and could
    # add to a fade regardless of thesis_kind. A fade's edge is the trip TO the mean — enlarging it
    # mid-trip is the adverse late-chase the pyramid gate names. exit_policy=None (legacy) keeps the
    # pre-S5 behavior.
    charter = frame.position.charter
    if charter is not None and charter.second_entry == "NONE":
        return None
    thesis_kind = (
        charter.thesis_kind
        if charter is not None
        else (
            frame.position.exit_policy.thesis_kind
            if frame.position.exit_policy is not None
            else None
        )
    )
    # CHARTER-FIRST (safety REFUTE F3): exit_policy rides the scenario-store row and vanishes with
    # it (reaper/절단), while the charter is a durable position-row birth fact carrying the same
    # thesis_kind — keying the rule on the perishable copy would fail OPEN exactly when the store
    # row is gone. Legacy (no charter AND no policy) keeps the pre-S5 behavior.
    if thesis_kind is ThesisKind.MEAN_REVERSION:
        return None
    # S5 (F5 판정 1): a chartered position draws BOTH families from ONE unit budget.
    if secondary_add_cap_reached(
        consumed_rung_ids,
        config,
        unit_budget=effective_add_unit_budget(frame.position.charter),
    ):
        return None
    rung_id = secondary_rung_id(read.scenario_id)
    if rung_id in consumed_rung_ids:
        return None
    if read.target_near_edge is None:
        return None  # no planned objective -> nothing for 06's fee floor to price -> no add
    band = secondary_add_band(frame, read)
    if band is None:
        return None
    side = frame.position.side
    if not _is_pullback_band(side, band, frame.mark_price):
        return None  # an upward (LONG) / downward (SHORT) chase, not a pullback scale-in
    if _chase_beyond_band(side, band, frame.mark_price, config):
        # B6 F-2 근접 핀: the pullback test above is one-sided (no distance), and THIS family fills at
        # the market mark — so a rung the price already left by more than the permitted band widths
        # would be chased, not scaled into.
        return None
    if not _ladder_dip_hold_resume(
        side, band, candles, window=config.add_confirm_window_bars
    ):
        return None  # no confirmed dip-hold-resume inside the window (터치≠확정 / 이탈≠눌림)
    return PlannedAddLeg(
        leg_id=rung_id, band=band, target_near_edge=read.target_near_edge
    )


__all__ = [
    "SECONDARY_LEG_PREFIX",
    "FreshScenarioRead",
    "SecondaryRelation",
    "classify_secondary_relation",
    "classify_secondary_situations",
    "evaluate_secondary_situations",
    "elect_secondary_read",
    "secondary_add_band",
    "secondary_add_cap_reached",
    "secondary_chase_beyond_band",
    "secondary_permission",
    "secondary_support_fact",
    "secondary_rung_id",
    "secondary_units_on",
]
