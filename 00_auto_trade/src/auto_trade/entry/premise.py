"""Entry premises: what had to be TRUE for this intent, re-checkable at execution time.

THE PROBLEM CLASS (U3). A scenario's premises are proved at three different instants — the
setup is BORN on one frame (structure, evidence, the overlays it was admitted under), it
PERSISTS across the live market (regime, gating overlays), and its trigger CONFIRMS on a
closed bar — and all three are then folded into one :class:`~auto_trade.entry.models.EntryIntent`
that the order lane consumes SECONDS TO MINUTES LATER. Until this module existed nothing
re-checked them: ``app/entry_execution._intent_refusal`` re-read the durable leg terminal
(INVALIDATED / EXPIRED) and the raw invalidation boundary, which are the *price* premises
only. ``entry/watcher.py`` says so verbatim about the persistent axis:

    "Residual, bounded and deliberate: an overlay that switches ON after materialization is
     no longer re-checked for a strategy that did not declare it."

That residual is what this module closes, and it closes it WITHOUT re-applying the blanket
overlay veto the watcher correctly refuses: a premise is breached by a CHANGE SINCE THE
TRIGGER, never by the mere presence of an overlay. A weapon whose thesis IS a regime was
triggered inside it, so that regime is part of its premise and can never breach it.

THE THREE AXES (each is a change detector over one observable):

  * ``birth``      — the stored scenario row's own declaration: ``input_digest``,
                     blueprint version, the birth-frame overlays it was stamped with, and
                     its invalidation boundary/rule. Also carries the DECLARED-EXECUTION
                     half (``semantic_revision``) so a declaration edit under a live intent
                     is visible without reading the withdrawal table.
  * ``persistent`` — the live market premise: primary regime + the overlays that can still
                     gate a decision (``observe.models.OBSERVE_ONLY_OVERLAYS`` is the demotion
                     SSOT, so an overlay demoted to record-only stops breaching the premise on
                     the same commit that stops it gating a detector).
  * ``trigger``    — the confirmation coordinates the intent rode: the leg's entry band,
                     its trigger event/confirmation/timeframe, whether the confirmation was
                     beyond the band, and the closed-bar validation CONTRACT digest.

UNOBSERVED IS NOT BREACHED (the "미관측 시 행동" contract, recorded here because it is a
decision). Every comparison below takes ``None`` to mean "this premise could not be observed
at this instant" and returns NO breach:

  * the entry lane keeps its own fail-closed guards (kill authority, the 06 risk gate, the
    invalidation boundary, the duplicate guard) — none of which this module touches — so an
    unreadable premise never removes a safety line, it only removes this EXTRA refusal;
  * the opposite choice (cancel on absence) turns one lagging snapshot registry or one
    unreadable scenario row into a book-wide supply outage, which is the failure this
    project has already paid for twice (E-5 / 2026-09-06);
  * it matches the precedent the same pipeline documents for its other observational axis
    ("an unreadable axis must never block an entry" — ``_range_vol_pct``).

A breach, by contrast, is NEVER silent: it cancels the intent with the explicit durable
reason ``premise_invalidated:<axis>`` (:data:`PREMISE_REFUSAL_PREFIX`), which is recorded on
the leg's permanent runtime receipt.

WHY THE DIGESTS ARE COMPUTED HERE AND NOT REUSED. ``infra/scenario_store`` owns two
fingerprints already (``geometry_digest_from_payload`` for setup dedup,
``semantic_digest_from_payload`` for declaration withdrawal). Neither is this: both are
computed over the stored PAYLOAD dict for a WRITE-time decision, while these are computed
over the in-memory dataclasses for a READ-time comparison, and — critically — both sides of
every comparison here go through the SAME function, so the two cannot drift apart the way
two independently-maintained fingerprints of "the same" thing would.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional, Tuple

from auto_trade.entry.models import PremiseSet, PREMISE_REFUSAL_PREFIX
from auto_trade.observe.models import (
    OBSERVE_ONLY_OVERLAYS,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
)
from auto_trade.levels.models import LevelBook, LevelBookQuality
from auto_trade.scenario.blueprint import LocationRule
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
)
from auto_trade.scenario.models import LegSpec, ScenarioCandidate
from auto_trade.scenario.structure_location import (
    HELD_COUNTER_CODE,
    NO_ROOM_CODE,
    assess_structure_location,
)

#: The three premise axes, in the order a trade acquires them.
AXIS_BIRTH = "birth"
AXIS_PERSISTENT = "persistent"
AXIS_TRIGGER = "trigger"
#: Not a market axis: the premise row's own CLOCK. A proof stamped in the future of the decision
#: instant is a corrupt record, and a corrupt record is not permission to create exposure.
AXIS_CLOCK = "clock"
#: The live STRUCTURE the entry was placed into (U3e / U12). Not part of the stored declaration:
#: it is measured on the level book at the decision clock, which is why it is an axis of its own.
AXIS_STRUCTURE = "structure"

#: The ONLY structure verdicts that may cancel live risk-increasing work, mapped to the detail
#: this module records. Deliberately a SHORT ALLOW-LIST, not "every materializer DEFER":
#:
#:   * ``held_counter_structure`` — an opposing level that has already rejected price sits inside
#:     the entry's no-approach distance. That is a market FACT about the coordinates this intent
#:     is still waiting at, and it is exactly the SOL-shaped case (a short resting into support
#:     that formed after the setup was drawn).
#:   * ``no_room`` — the first obstacle ahead is nearer than the runway the trade needs to pay
#:     for itself. Same character: measurable, and falsifying the setup rather than our view of it.
#:
#: EXCLUDED ON PURPOSE (astra A7d landing note warned against a blanket rule):
#:   * ``degenerate_stop`` — a statement about the candidate's own geometry, which
#:     ``scenario/geometry`` already judged at birth; re-judging it here would cancel live
#:     entries on a policy scalar rather than on the market.
#:   * ``no_backing_structure`` — only defined for ``AT_STRUCTURE`` weapons, and the entry lane
#:     cannot know a stored candidate's ``location_rule`` (the blueprint owns it and is not
#:     persisted). Judging it on a guessed rule would be an invented verdict.
#:   * every DATA-INSUFFICIENCY outcome — an unusable/absent book is UNOBSERVED, never a breach.
CANCELLING_STRUCTURE_CODES = {
    HELD_COUNTER_CODE: "held_counter_structure",
    NO_ROOM_CODE: "no_room",
}

#: The regime labels that are a STATEMENT ABOUT THE MARKET. The other two are statements about
#: the MEASUREMENT — ``observe/conditions._regime_from_axes`` resolves TRANSITION for "no decisive
#: axis / two decisive axes that disagree" and UNKNOWN for "neither axis computable" — so neither
#: can refute a premise (see :func:`persistent_breach`). Mirrors that module's own
#: ``_DECISIVE_AXIS_STATES`` one layer up, off the enum so a renamed label fails loudly.
_DECISIVE_REGIMES = frozenset({MarketRegime.TREND.value, MarketRegime.RANGE.value})


def _digest(document: object) -> str:
    return hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def birth_premise_digest(candidate: ScenarioCandidate) -> str:
    """Fingerprint the premises the SETUP was born with (immutable for that row)."""
    return _digest(
        {
            "schema": 1,
            "input_digest": candidate.input_digest,
            "blueprint_id": candidate.blueprint_id,
            "blueprint_version": candidate.blueprint_version,
            "opinion_id": candidate.opinion_id,
            "side": candidate.side.value,
            "style": candidate.style,
            # The birth-frame overlays the materializer stamped. They are the record of which
            # market state the blueprint admitted this setup under.
            "market_overlays": sorted(candidate.market_overlays),
            "invalidation_boundary": candidate.invalidation.boundary,
            "invalidation_rule": candidate.invalidation.observation_rule,
        }
    )


def semantic_revision_of(candidate: ScenarioCandidate) -> str:
    """Fingerprint the DECLARED-EXECUTION half of the setup (the "semantic revision").

    Labels are contract keys, so their order and duplicates do not change the declared set —
    the same normalisation ``infra/scenario_store.semantic_digest_from_payload`` applies for
    its own (write-time, dedup) purpose. This one exists so the entry lane can detect a
    declaration edit under a live intent from the candidate it already has in hand.
    """
    return _digest(
        {
            "schema": 1,
            "blueprint_id": candidate.blueprint_id,
            "blueprint_version": candidate.blueprint_version,
            "disqualifiers": sorted(set(candidate.thesis_plan.disqualifiers)),
            "eligibility_conditions": sorted(set(candidate.thesis_plan.eligibility_conditions)),
            "leg_failure_policies": [
                {"leg_id": leg.leg_id, "on_fail": leg.on_fail, "role": leg.role.value}
                for leg in sorted(candidate.legs, key=lambda item: item.leg_id)
            ],
        }
    )


def persistent_premise_digest(
    *, primary_regime: str, overlays: Iterable[MarketOverlay]
) -> str:
    """Fingerprint the LIVE market premise (regime + the overlays that can still gate)."""
    return _digest(
        {
            "schema": 1,
            "primary_regime": primary_regime,
            "gating_overlays": sorted(gating_overlay_values(overlays)),
        }
    )


def conditions_premise_digest(conditions: MarketConditionSet) -> str:
    """:func:`persistent_premise_digest` for a whole observed condition set."""
    return persistent_premise_digest(
        primary_regime=conditions.primary_regime.value, overlays=conditions.overlays
    )


def gating_overlay_values(overlays: Iterable[MarketOverlay]) -> frozenset[str]:
    """The decision-relevant overlay names, as the premise records them.

    ``OBSERVE_ONLY_OVERLAYS`` is the demotion SSOT, so reading it here keeps this axis in
    lockstep with 03/04: an overlay demoted to record-only stops breaching the premise on the
    same commit that stops it gating a detector. It is subtracted DIRECTLY rather than through
    ``observe.models.gating_overlays``, because that helper answers a different question — "of
    the overlays THIS blueprint declared blocking, which are active" — and its blocked set is
    exactly what the entry lane does not hold (``entry/watcher``: this lane has a candidate, not
    its blueprint). Passing it an empty blocked set would silently return the empty set, i.e. a
    guard that can never fire.
    """
    return frozenset(
        overlay.value for overlay in (frozenset(overlays) - OBSERVE_ONLY_OVERLAYS)
    )


def trigger_premise_digest(leg: LegSpec, *, confirmed_beyond_band: bool) -> str:
    """Fingerprint the CONFIRMATION coordinates the intent rode.

    DECLARATION ONLY. The closed-bar proof's CONTRACT used to be hashed in here too, which made
    the whole axis un-evaluable whenever that contract could not be read: an unreadable/absent
    ``validation_json`` produced ``digest=None``, the re-derivation then hashed a different
    document, and a STORAGE fault was reported as ``trigger_declaration_changed`` (astra A7 S2,
    reproduced with malformed JSON). Unobserved is not breached, so the contract is carried
    beside the digest (:attr:`PremiseSet.validation_contract`) and compared only when it is
    actually observable — see :func:`trigger_breach`.
    """
    return _digest(
        {
            "schema": 2,
            "leg_id": leg.leg_id,
            "role": leg.role.value,
            "band_low": leg.band.low,
            "band_high": leg.band.high,
            "band_reference": leg.band.reference,
            "trigger_event": leg.trigger.event,
            "trigger_confirmation": leg.trigger.confirmation,
            "trigger_timeframe": leg.trigger.timeframe,
            "confirmed_beyond_band": bool(confirmed_beyond_band),
        }
    )


def build_premise_set(
    candidate: ScenarioCandidate,
    leg: LegSpec,
    conditions: MarketConditionSet,
    *,
    confirmed_beyond_band: bool,
    validation_contract_digest: Optional[str],
    validated_through: datetime,
) -> PremiseSet:
    """Assemble the premise bundle an intent carries, at the instant all three held."""
    return PremiseSet(
        birth_digest=birth_premise_digest(candidate),
        persistent_digest=conditions_premise_digest(conditions),
        trigger_digest=trigger_premise_digest(
            leg, confirmed_beyond_band=confirmed_beyond_band
        ),
        validation_contract=validation_contract_digest,
        validated_through=validated_through,
        semantic_revision=semantic_revision_of(candidate),
        primary_regime=conditions.primary_regime.value,
        gating_overlays=gating_overlay_values(conditions.overlays),
        # Carried so ``trigger_breach`` can re-derive the SAME digest from the stored leg spec
        # alone. Dropping it here would make every trigger re-check compare a
        # ``confirmed_beyond_band=False`` re-derivation against a ``True`` original and cancel
        # every closed-reclaim entry.
        confirmed_beyond_band_claim=bool(confirmed_beyond_band),
    )


def birth_breach(premise: PremiseSet, candidate: Optional[ScenarioCandidate]) -> Optional[str]:
    """``None`` = unobserved or unchanged; otherwise the axis detail that changed."""
    if candidate is None:
        return None
    if birth_premise_digest(candidate) != premise.birth_digest:
        return "birth_declaration_changed"
    if semantic_revision_of(candidate) != premise.semantic_revision:
        return "semantic_revision_changed"
    return None


def persistent_breach(
    premise: PremiseSet, conditions: Optional[MarketConditionSet]
) -> Optional[str]:
    """A DECISIVE regime flip, or a gating overlay that switched ON since the trigger.

    An overlay switching OFF is deliberately NOT a breach: the setup was triggered under the
    stricter state, so the looser one cannot invalidate it (the asymmetry is the whole reason
    this is not the blanket veto ``entry/watcher`` refuses).

    THE REGIME COMPARISON IS DECISIVE-TO-DECISIVE ONLY (safety REFUTE S1-1, 2026-09-13). Two of
    the four labels are not market states at all, they are statements about the MEASUREMENT:
    ``observe/conditions`` documents TRANSITION as "two decisive axes that disagree" OR "no
    decisive axis (all neutral/abstaining)", and UNKNOWN as "neither axis computable". Reading
    TREND -> TRANSITION as a refutation therefore cancels a live intent because an axis stopped
    having an opinion — which is precisely the unobservability this module's own contract says
    must NOT breach, and with the ADX axis unhysteresed (``_axis_state``, strict >25 / <20) a
    sub-point drift at any bar close would retire armed setups book-wide. Only a decisive label
    replaced by the OPPOSITE decisive label is evidence that the premise is false.
    """
    if conditions is None:
        return None
    current = conditions.primary_regime.value
    if (
        premise.primary_regime in _DECISIVE_REGIMES
        and current in _DECISIVE_REGIMES
        and current != premise.primary_regime
    ):
        return f"regime:{premise.primary_regime}->{current}"
    appeared = gating_overlay_values(conditions.overlays) - premise.gating_overlays
    if appeared:
        return "overlay:" + ",".join(sorted(appeared))
    return None


def trigger_breach(
    premise: PremiseSet,
    leg: Optional[LegSpec],
    *,
    validation_contract_digest: Optional[str],
) -> Optional[str]:
    """The leg's declared confirmation coordinates, re-derived from the stored spec.

    TWO SEPARATE COMPARISONS, because they have different observability (astra A7 S2):

      * the DECLARATION (band / trigger / role / confirmation placement) is always readable off
        the stored leg spec, so it is always compared;
      * the closed-bar VALIDATION CONTRACT is compared only when BOTH sides are actually known.
        ``read_entry_premise_context`` yields ``None`` for a contract it could not read, so an
        unreadable/absent ``validation_json`` simply has nothing to compare — it cannot reach a
        verdict at all. That is the whole fix: the contract used to be hashed INTO the
        declaration digest, so a malformed row changed the hash and a storage fault was reported
        as ``trigger_declaration_changed`` (reproduced by the reviewer on an in-memory DB).

    There is deliberately no ``validation_observed`` switch here. One was written and then
    removed: with the digests split, an unobservable contract is already ``None``, so the flag
    could not change any verdict — a parameter that guards nothing reads like a guard and is
    worse than none. The observability FACT still travels on
    ``EntryPremiseContext.validation_observed`` / ``validation_unobserved_reason``, where it has
    a real consumer (the store's warning distinguishes "no contract" from "unreadable contract").
    """
    if leg is None:
        return None
    if trigger_premise_digest(
        leg, confirmed_beyond_band=premise.confirmed_beyond_band_claim
    ) != premise.trigger_digest:
        return "trigger_declaration_changed"
    if (
        validation_contract_digest is not None
        and premise.validation_contract is not None
        and validation_contract_digest != premise.validation_contract
    ):
        return "validation_contract_changed"
    return None


def structure_breach(
    candidate: Optional[ScenarioCandidate],
    level_book: Optional[LevelBook],
    *,
    decision_at: datetime,
    target_policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
) -> Optional[str]:
    """Whether the LIVE structure now refutes this entry's coordinates (U3e, astra A8 S1).

    THE GAP THIS CLOSES. The other three axes compare STORED declarations; U12 added a gate that
    only the materializer runs, so a setup admitted before a level formed keeps its WAITING or
    RESTING entry alive through a structure conflict that would DEFER the very same candidate if
    it were materialised now. The reviewer's shape: a short resting into a support that the
    market has since put in underneath it.

    PURE RE-MEASUREMENT, NOT RE-MATERIALISATION. ``assess_structure_location`` is a pure function
    over (stored candidate coordinates, live level book); the materializer is not re-run, no
    weapon executes, and nothing about the candidate is rewritten.

    POINT IN TIME. The book must have been knowable at ``decision_at``: its ``watermark`` is the
    snapshot's ``coherent_watermark``, so a book built from a frame the lane could not yet have
    seen is refused here the same way ``observable_conditions`` refuses such a frame.

    UNOBSERVED IS NOT BREACHED, as everywhere else in this module: no candidate, no book, an
    UNUSABLE book, a symbol mismatch or a future watermark all return ``None``.
    """
    if candidate is None or level_book is None:
        return None
    if level_book.quality is LevelBookQuality.UNUSABLE:
        return None
    if level_book.symbol != candidate.symbol:
        return None
    watermark = getattr(level_book, "watermark", None)
    if not isinstance(watermark, datetime) or watermark > decision_at:
        return None
    verdict = assess_structure_location(
        candidate,
        level_book,
        # OWN_STRUCTURE is not a guess about the weapon: it is the one rule under which the two
        # codes this function accepts are computed identically for every weapon, and the only
        # rule-dependent verdict (``no_backing_structure``) is excluded by the allow-list above.
        location_rule=LocationRule.OWN_STRUCTURE,
        target_policy=target_policy,
    )
    detail = CANCELLING_STRUCTURE_CODES.get(verdict.reason)
    return None if detail is None else detail


def is_premise_refusal(reason: Optional[str]) -> bool:
    """Whether ``reason`` is one of this module's verdicts (prefix, never a substring search)."""
    return bool(reason) and reason.startswith(PREMISE_REFUSAL_PREFIX)


#: The ONLY wrappers a durable reason may acquire on its way out of this lane, innermost
#: last. ``infra/effect_store.cancel_passive_order`` stores ``canceled:<reason>`` and
#: ``app/entry_execution._settle_terminal_passive`` reads that back as
#: ``passive_<terminal reason>`` — so the only composite a crash can replay is
#: ``passive_canceled:<reason>``. Enumerated rather than searched for (astra A7c): a
#: substring hunt for ``:premise_invalidated:`` would also accept a wrapper nobody defined.
REASON_WRAPPERS = ("passive_", "canceled:")


def unwrap_reason(reason: Optional[str]) -> Optional[str]:
    """Strip the declared wrappers off ``reason`` and return the bare reason.

    Only the prefixes in :data:`REASON_WRAPPERS` are removed, each at most once and in the
    order a composition layer can apply them, so the result is the reason some lane actually
    produced — never a fragment carved out of an arbitrary string.
    """
    if not isinstance(reason, str) or not reason:
        return None
    bare = reason
    for wrapper in REASON_WRAPPERS:
        if bare.startswith(wrapper):
            bare = bare[len(wrapper):]
    return bare or None


def premise_refusal_within(reason: Optional[str]) -> Optional[str]:
    """The premise verdict ``reason`` IS or WRAPS, else ``None`` (astra A7b S1 / A7c).

    A crash between the cancel commit and the scenario resolve delivers the verdict as
    ``passive_canceled:premise_invalidated:persistent:...`` — which a plain prefix test misses
    and the legacy ``"invalidat" in reason`` branch happily claimed, labelling a permission
    denial as a STRUCTURAL closed-bar invalidation.

    The composite is DECOMPOSED by the declared wrapper table and the result is then
    prefix-tested, so recognition depends on wrappers this project actually defines rather
    than on where a colon happens to fall. The verdict is returned (not just a bool) so the
    disposition recorded after a crash is BYTE-IDENTICAL to the one the uninterrupted path
    records: learning must not be able to tell the two apart.
    """
    bare = unwrap_reason(reason)
    return bare if is_premise_refusal(bare) else None


def observable_conditions(
    snapshot, *, decision_at: datetime
) -> Tuple[Optional[MarketConditionSet], Optional[str]]:
    """The snapshot's conditions IF they were knowable at ``decision_at`` — else why not.

    THE S0 THIS CLOSES (astra A7, reproduced). ``CoherentSnapshotRegistry.current(t)`` filters on
    ``coherent_watermark`` — the BAR watermark — and on frame age. It does not bound the frame's
    KNOWLEDGE clock, and nothing forbids a snapshot with ``coherent_watermark = t`` and
    ``captured_at = t + 10s``: the reviewer published exactly that, with a RANGE regime whose
    ``entered_at`` was also ``t + 10s``, and the premise check cancelled a TREND intent at
    decision time ``t``. That is a future market state deciding a past entry — lookahead, and the
    one thing this project treats as S0 in either direction (learning or execution).

    Both clocks are therefore bounded here, at the consumer, because only the consumer knows the
    decision instant: ``captured_at`` (when we learned the frame) and the regime's own
    ``entered_at`` (when the state it reports began). A frame we could not yet have seen is
    UNOBSERVED — the caller must not cancel on it — never "breached", so the reason is returned
    for the log rather than converted into a refusal.
    """
    if snapshot is None:
        return None, "no_frame"
    captured_at = getattr(snapshot, "captured_at", None)
    if not isinstance(captured_at, datetime):
        return None, "frame_has_no_knowledge_clock"
    if captured_at > decision_at:
        return None, f"frame_captured_after_decision:{captured_at.isoformat()}"
    conditions = getattr(snapshot, "market_conditions", None)
    if conditions is None:
        return None, "frame_has_no_conditions"
    entered_at = getattr(conditions, "entered_at", None)
    if isinstance(entered_at, datetime) and entered_at > decision_at:
        return None, f"regime_entered_after_decision:{entered_at.isoformat()}"
    return conditions, None


def premise_refusal(
    premise: Optional[PremiseSet],
    *,
    candidate: Optional[ScenarioCandidate],
    conditions: Optional[MarketConditionSet],
    leg: Optional[LegSpec],
    validation_contract_digest: Optional[str],
    decision_at: Optional[datetime] = None,
    level_book: Optional[LevelBook] = None,
    target_policy: Optional[StructuralTargetPolicy] = None,
) -> Optional[str]:
    """The single verdict the entry lane consumes at intent / reservation / submit / pending.

    Returns ``None`` (proceed) or ``"premise_invalidated:<axis>:<detail>"``. ``premise is
    None`` is a pre-U3 durable intent row: it carries no premise to re-check, so it keeps its
    original behaviour exactly (no new refusal on an upgrade boundary).

    ``decision_at`` makes ``validated_through`` LOAD-BEARING rather than decoration (astra A7
    ⑥): a premise whose proof instant lies in the FUTURE of the decision clock is a clock fault
    — the row claims to have been verified at a time that has not happened — and it REFUSES THE
    ENTRY on the ``clock`` axis.

    That is a deliberate reversal of U3b, which returned ``None`` here so as not to "judge on a
    corrupt clock". The reviewer ran the whole in-memory pipeline against it: ``validated_through
    = t + 1 day`` with an ALREADY OBSERVABLE TREND->RANGE reversal produced ``filled=1,
    risk_denied=0`` (astra A7b S1). ``None`` is not neutrality to the consumer — it is the word
    "proceed", and this lane only ever calls this function to decide whether to create exposure.
    Fail-open belongs to the UNOBSERVED case (no frame, no row, a frame we could not yet have
    seen), where nothing is known. A future proof instant is not unobserved: it is a record that
    contradicts itself, which is precisely the state no entry may be authorised on.

    Staleness in the OTHER direction is deliberately NOT gated: no cadence for "how old may a
    premise proof be" has been measured, and inventing one here would retire live setups on an
    unmeasured number.
    """
    if premise is None:
        return None
    if decision_at is not None and premise.validated_through > decision_at:
        return f"{PREMISE_REFUSAL_PREFIX}{AXIS_CLOCK}:validated_through_in_future"
    for axis, detail in (
        (AXIS_BIRTH, birth_breach(premise, candidate)),
        (AXIS_PERSISTENT, persistent_breach(premise, conditions)),
        (
            AXIS_STRUCTURE,
            None if decision_at is None else structure_breach(
                candidate, level_book, decision_at=decision_at,
                target_policy=(
                    DEFAULT_STRUCTURAL_TARGET_POLICY if target_policy is None
                    else target_policy
                ),
            ),
        ),
        (
            AXIS_TRIGGER,
            trigger_breach(
                premise, leg, validation_contract_digest=validation_contract_digest
            ),
        ),
    ):
        if detail is not None:
            return f"{PREMISE_REFUSAL_PREFIX}{axis}:{detail}"
    return None


__all__ = [
    "AXIS_BIRTH",
    "AXIS_CLOCK",
    "AXIS_STRUCTURE",
    "AXIS_PERSISTENT",
    "AXIS_TRIGGER",
    "birth_breach",
    "birth_premise_digest",
    "build_premise_set",
    "conditions_premise_digest",
    "gating_overlay_values",
    "is_premise_refusal",
    "persistent_breach",
    "persistent_premise_digest",
    "observable_conditions",
    "premise_refusal",
    "premise_refusal_within",
    "CANCELLING_STRUCTURE_CODES",
    "REASON_WRAPPERS",
    "unwrap_reason",
    "semantic_revision_of",
    "structure_breach",
    "trigger_breach",
    "trigger_premise_digest",
]
