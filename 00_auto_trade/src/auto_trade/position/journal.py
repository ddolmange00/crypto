"""Pure append-only decision-attribution contract (08 plan §1 ``journal.py``).

08 manage produces exactly one elected :class:`~auto_trade.position.models.ManageDecision` per
position per tick. This module is the **pure record schema + codec** for the durable manage
decision journal (M9-a): it maps that elected decision — plus the suppressed alternatives, the R
coordinates already read this tick, and the assembled directive / add-intent summary — into ONE
frozen, JSON-round-trippable :class:`ManageDecisionRecord`.

Purity + point-in-time discipline:

* **No I/O.** The durable persistence is :class:`~auto_trade.storage.decision_journal.SqliteDecisionJournal`;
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

from auto_trade.execution.protection import (
    PROTECTION_QUANTITY_TOLERANCE,
    ProtectionExpectationV1,
)
from auto_trade.position.charter import charter_digest
from auto_trade.position.intent import (
    FlattenDirective,
    ManageIntent,
    ManageProtectiveDirective,
    ReduceDirective,
)
from auto_trade.position.lifecycle import (
    LifecyclePendingFacts,
    LifecycleState,
    LifecycleTransition,
)
from auto_trade.position.conviction import Conviction, ConvictionGroup, GroupEvidence
from auto_trade.position.flow_facts import (
    FLOW_FACTOR_IDS,
    AdverseFlowConfig,
    FactorEvaluationState,
    FlowFactorEvaluation,
    FlowMetricEvidence,
    FlowReads,
    validate_flow_factor_evaluations,
)
from auto_trade.position.evaluations import (
    PredicateEvaluationV1,
    PredicateState,
    ProducerEvaluationBatchV1,
    ResolverReplayInputsV1,
    compose_producer_facts,
)
from auto_trade.position.models import (
    ManageAction,
    ManageDecision,
    ManageMode,
    ProposedGeometry,
    Situation,
    SituationFact,
)
from auto_trade.position.ports import MARK_BASES, ManageFrame
from auto_trade.market_data.source_fields import SNAPSHOT_MARK_BASIS
from auto_trade.position.signal_flow import SignalFlowCensus, SignalFlowExcess
from auto_trade.position.outlook import PositionOutlook
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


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
class DecisionFactSnapshot:
    situation: str
    observed_at: datetime
    evidence_refs: Tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "situation", _require_text(self.situation, "situation"))
        _require_aware(self.observed_at, "observed_at")
        refs = tuple(_require_text(ref, "evidence_ref") for ref in self.evidence_refs)
        if not refs or len(refs) != len(set(refs)):
            raise ValueError("fact evidence_refs must be non-empty and unique")
        object.__setattr__(self, "evidence_refs", refs)


@dataclass(frozen=True)
class GroupEvidenceSnapshot:
    group_id: str
    value: Optional[float]
    age_sec: Optional[float]
    half_life_sec: Optional[float]
    contribution: Optional[float]

    def __post_init__(self) -> None:
        object.__setattr__(self, "group_id", _require_text(self.group_id, "group_id"))
        for name in ("value", "age_sec", "half_life_sec", "contribution"):
            object.__setattr__(self, name, _require_optional_finite(getattr(self, name), name))


@dataclass(frozen=True)
class DecisionContextSnapshotV1:
    """First promotion-grade context slice for one journalled logical manage decision.

    V1 deliberately covers the complete firing lattice plus flow/group evidence.  It is not yet a
    semantic replay of every manage classifier; unsupported no-effect occurrences remain outside the
    parent decision journal and are reported as such in the active plan.
    """

    decision_id: str
    evaluated_at: datetime
    available_at: datetime
    runtime_config_digest: str
    policy_version: str
    elected_evidence_refs: Tuple[str, ...]
    firing_facts: Tuple[DecisionFactSnapshot, ...]
    flow_reads: FlowReads
    flow_factor_evaluations: Tuple[FlowFactorEvaluation, ...]
    group_evidence: Tuple[GroupEvidenceSnapshot, ...]
    producer_evaluations: Tuple[ProducerEvaluationBatchV1, ...] = ()
    resolver_replay_inputs: Optional[ResolverReplayInputsV1] = None
    semantic_replay_input_json: Optional[str] = None
    semantic_replay_code_digest: Optional[str] = None
    semantic_replay_overlay_kind: str = "none"
    semantic_replay_overlay_input_json: Optional[str] = None
    semantic_plan_digest: Optional[str] = None
    schema_version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "decision_id", _require_text(self.decision_id, "decision_id"))
        object.__setattr__(
            self,
            "runtime_config_digest",
            _require_text(self.runtime_config_digest, "runtime_config_digest"),
        )
        object.__setattr__(
            self, "policy_version", _require_text(self.policy_version, "policy_version")
        )
        _require_aware(self.evaluated_at, "evaluated_at")
        _require_aware(self.available_at, "available_at")
        if self.available_at < self.evaluated_at:
            raise ValueError("context available_at must not precede evaluated_at")
        if self.schema_version not in (1, 2, 3):
            raise ValueError("unsupported decision context schema_version")
        if self.schema_version == 1 and self.producer_evaluations:
            raise ValueError("schema v1 cannot carry producer evaluations")
        if self.schema_version in (2, 3) and not self.producer_evaluations:
            raise ValueError("schema v2+ requires producer evaluations")
        if self.schema_version in (2, 3) and not isinstance(
            self.resolver_replay_inputs, ResolverReplayInputsV1
        ):
            raise ValueError("schema v2+ requires resolver replay inputs")
        if self.schema_version == 1 and self.resolver_replay_inputs is not None:
            raise ValueError("schema v1 cannot carry resolver replay inputs")
        replay_values = (
            self.semantic_replay_input_json,
            self.semantic_replay_code_digest,
            self.semantic_plan_digest,
        )
        if self.schema_version == 3:
            if not all(isinstance(value, str) and value.strip() for value in replay_values):
                raise ValueError("schema v3 requires full semantic replay payloads")
            try:
                json.loads(self.semantic_replay_input_json or "")
            except (TypeError, ValueError) as exc:
                raise ValueError("semantic replay input must be JSON") from exc
            if self.semantic_replay_overlay_kind not in {"none", "playbook", "llm_clamp"}:
                raise ValueError("unsupported semantic replay overlay kind")
            if self.semantic_replay_overlay_kind == "none":
                if self.semantic_replay_overlay_input_json is not None:
                    raise ValueError("none overlay cannot carry replay input")
            elif not self.semantic_replay_overlay_input_json:
                raise ValueError("semantic replay overlay input is required")
        elif any(value is not None for value in replay_values) or (
            self.semantic_replay_overlay_kind != "none"
            or self.semantic_replay_overlay_input_json is not None
        ):
            raise ValueError("schema v1/v2 cannot carry full semantic replay payloads")
        if not all(
            isinstance(item, ProducerEvaluationBatchV1)
            for item in self.producer_evaluations
        ):
            raise ValueError("producer_evaluations are invalid")
        producer_ids = tuple(item.producer_id for item in self.producer_evaluations)
        if len(producer_ids) != len(set(producer_ids)):
            raise ValueError("producer_evaluations contain duplicate producer ids")
        refs = tuple(_require_text(ref, "elected_evidence_ref") for ref in self.elected_evidence_refs)
        if not refs or len(refs) != len(set(refs)):
            raise ValueError("elected_evidence_refs must be non-empty and unique")
        object.__setattr__(self, "elected_evidence_refs", refs)
        if not self.firing_facts or not all(
            isinstance(fact, DecisionFactSnapshot) for fact in self.firing_facts
        ):
            raise ValueError("firing_facts must contain DecisionFactSnapshot values")
        situations = tuple(fact.situation for fact in self.firing_facts)
        if len(situations) != len(set(situations)):
            raise ValueError("firing fact situations must be unique")
        if any(fact.observed_at != self.evaluated_at for fact in self.firing_facts):
            raise ValueError("firing facts must belong to the context evaluated_at frame")
        if self.schema_version in (2, 3):
            stored_fact_rows = {
                (fact.situation, fact.observed_at, tuple(fact.evidence_refs))
                for fact in self.firing_facts
            }
            producer_fact_rows = {
                (fact.situation.value, fact.observed_at, tuple(fact.evidence_refs))
                for fact in compose_producer_facts(self.producer_evaluations)
            }
            if producer_fact_rows != stored_fact_rows:
                raise ValueError("producer evaluations do not close the firing fact lattice")
        if not isinstance(self.flow_reads, FlowReads):
            raise ValueError("flow_reads must be a FlowReads")
        if not all(
            isinstance(item, FlowFactorEvaluation)
            for item in self.flow_factor_evaluations
        ):
            raise ValueError("flow_factor_evaluations are invalid")
        factor_ids = tuple(item.factor_id for item in self.flow_factor_evaluations)
        if len(factor_ids) != len(FLOW_FACTOR_IDS) or set(factor_ids) != set(FLOW_FACTOR_IDS):
            raise ValueError("flow factors must contain each canonical factor exactly once")
        factor_digests = {item.input_digest for item in self.flow_factor_evaluations}
        if len(factor_digests) != 1:
            raise ValueError("flow factors must bind to one common input digest")
        metric_fields = {
            "oi_delta_z": "oi_delta_z",
            "price_change_frac": "price_change_frac",
            "taker_ratio_z": "taker_ratio_z",
            "taker_ratio_run_signed": "taker_ratio_run_signed",
            "funding_pct_rank": "funding_pct_rank",
        }
        metric_by_id = {item.metric_id: item for item in self.flow_reads.evidence}
        if self.flow_reads.source_status == "measured":
            if set(metric_by_id) != set(metric_fields):
                raise ValueError("measured flow reads require the five canonical metric evidences")
            for metric_id, field_name in metric_fields.items():
                if metric_by_id[metric_id].value != getattr(self.flow_reads, field_name):
                    raise ValueError("flow read value differs from its metric evidence")
        elif self.flow_reads.source_status in {"unwired", "error"}:
            if metric_by_id or any(
                getattr(self.flow_reads, field_name) is not None
                for field_name in metric_fields.values()
            ):
                raise ValueError("unwired/error flow reads cannot carry measured values")
        else:
            raise ValueError("decision context requires measured, unwired, or error flow reads")
        if not all(isinstance(item, GroupEvidenceSnapshot) for item in self.group_evidence):
            raise ValueError("group_evidence values are invalid")
        group_ids = tuple(item.group_id for item in self.group_evidence)
        if len(group_ids) != len(set(group_ids)):
            raise ValueError("group evidence ids must be unique")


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
    abstain_reasons: Tuple[str, ...] = ()
    suppressed_action: Optional[str] = None
    # Risk-reducing directive summary (execution parameters) — all None when no directive assembled.
    directive_action: Optional[str] = None
    directive_quantity: Optional[float] = None
    directive_close_position: Optional[bool] = None
    directive_stop_price: Optional[float] = None
    directive_residual_quantity: Optional[float] = None
    directive_full_close: Optional[bool] = None
    # Decision-time authoritative parent→child allocation if a PARTIAL REDUCE fills completely and
    # leaves a residual position. Sparse CONTENT: None is a legacy/unprovable expectation, never an
    # invitation to infer the expected topology from children created later.
    expected_protection_topology: Optional[Tuple[ProtectionExpectationV1, ...]] = None
    # Risk-increasing add-intent summary — all None when no add intent assembled.
    add_planned_leg_id: Optional[str] = None
    add_band_low: Optional[float] = None
    add_band_high: Optional[float] = None
    # ---- M10 lifecycle + pending provenance (2026-07-26) -------------------------------------
    # The reduced lifecycle transition and WHICH durable pending effect produced this tick's process
    # state. All ``None`` for a caller that supplies no lifecycle/pending facts, and every one of
    # these keys is OMITTED from the serialized payload when ``None`` (see :func:`_record_payload`) —
    # that sparseness is what keeps an already-committed row's ``payload_digest`` valid under BOTH
    # durable digest formulas without rewriting it (the Slice-11 lesson: a rewrite breaks the 09
    # ledger's ``record_digest`` links).
    lifecycle_before: Optional[str] = None
    lifecycle_after: Optional[str] = None
    transition_reason: Optional[str] = None
    pending_effect_id: Optional[str] = None
    pending_action: Optional[str] = None
    pending_since: Optional[datetime] = None
    protection_version: Optional[int] = None
    resume_disposition: Optional[str] = None
    # ---- P2-D0-c birth attribution cell (2026-07-26) --------------------------------------------
    # WHICH weapon/cell owned the position this decision managed — the four
    # :class:`~auto_trade.setup.edge.CellKey` axes (strategy_id · regime · side · style), flattened
    # one-scalar-per-axis like every other summary on this record.
    #
    # WHY on the record: the decision row used to say WHAT was decided but not WHOSE position it was,
    # and the only join that could answer it (``scenarios``) is REAPED by the Layer-0 dead-scenario
    # reaper — so "which weapon produced this loss" became unanswerable after the fact (measured
    # 2026-07-26: 0/108 exit reviews joinable to a surviving scenario row). Stamping the axes at
    # decision time removes the post-hoc join entirely.
    #
    # Point-in-time: these are BIRTH facts (the strategy/style the scenario was born with + the regime
    # bound at OPEN + the position's own side), all durably true before this tick — never the CURRENT
    # regime (that is the ADD re-approval key, a different question) and never a post-exit value.
    #
    # ALL FOUR or NONE, validated through the ``CellKey`` contract itself (one normalization dialect):
    # a half-labelled cell is a wiring defect, not a partial label. Every axis is OMITTED from the
    # serialized payload when ``None`` (see :data:`_SPARSE_KEYS`), so a record without them is
    # byte-identical to a pre-slice row and its stored ``payload_digest`` — plus every 09
    # ``record_digest`` link to it — stays valid without a rewrite.
    cell_strategy_id: Optional[str] = None
    cell_regime: Optional[str] = None
    cell_side: Optional[str] = None
    cell_style: Optional[str] = None
    # ---- S1 management-charter census (2026-07-27) ----------------------------------------------
    # WHICH per-position charter governed this decision (``charter_digest``) and the four birth
    # normalizers it was resolved from: ``kappa`` = stop distance in ATR, ``rho`` = structural room per
    # unit of risk, ``phi`` = round-trip cost per R, ``floor_r`` = how much of one R the protective
    # noise floor eats.
    #
    # WHY on the record: the thresholds a later slice re-expresses in these units must be chosen from a
    # MEASURED distribution, and the distribution only exists if each decision says what geometry it was
    # taken under. It also makes the charter's effect auditable the moment it starts having one: a
    # decision and the exact document that parameterized it are linked by digest.
    #
    # These are decision-time CONTENT, not provenance, so they stay INSIDE the content digest (the same
    # judgment P2-D0-c made for the birth cell): a decision re-recorded under a DIFFERENT charter would
    # be a genuine divergence, not benign process drift — and it cannot happen for a benign reason,
    # because the charter is immutable by mechanism (COALESCE first-write-wins).
    #
    # Point-in-time: the charter is a BIRTH fact, durably true before this tick. All five are omitted
    # from the payload when ``None`` (:data:`_SPARSE_KEYS`), so a record without a charter is
    # byte-identical to a pre-slice row and every already-stored ``payload_digest`` — plus the 09
    # ledger's ``record_digest`` links to it — stays valid without a rewrite.
    charter_digest: Optional[str] = None
    charter_kappa: Optional[float] = None
    charter_rho: Optional[float] = None
    charter_phi: Optional[float] = None
    charter_floor_r: Optional[float] = None
    # ---- Live decision frame (2026-09-05, ``observe/live_frame``) ---------------------------------
    # WHICH price definition the frame's ``mark_price`` (hence ``favorable_r`` / the directive
    # geometry) was judged on. Recorded ONLY when the frame was re-anchored on the stream quote
    # (``quote_mid``); absent = the coherent snapshot's premiumIndex mark — the only value before
    # this slice, so every pre-slice row and every snapshot-mark decision keep the exact byte shape.
    # CONTENT (inside the digest): a pure function of the frame's own identity, never re-read state.
    mark_basis: Optional[str] = None
    # ---- S7 SignalFlow census (2026-07-27) -------------------------------------------------------
    # WHAT the strategy layer was saying about THIS symbol while this decision was taken: how many
    # distinct scenario evidences arrived in the position's signal window agreeing with it
    # (``signal_same_*``) and opposing it (``signal_opposite_*``), and how many DISTINCT WEAPONS
    # produced each — the maximally conservative diversity discount of 설계 §5.5-1 (one weapon
    # re-emitting all window long counts as one).
    #
    # WHY on the record: the arrival rows are REAPED when the position closes (§8.3-5, the bound this
    # plane must have), so after the fact the decision row is the ONLY place the flow survives — and
    # "was there opposing pressure before this exit / this loss?" is exactly the question S8's
    # thresholds must be chosen from a MEASURED distribution to answer.
    #
    # 🔴 NOT the design's third key ``signal_opposite_pressure``: that is
    # ``clamp01((count − λ̂·w)/sqrt(λ̂·w)/z_ref)`` and BOTH ``z_ref`` and the shrinkage ``k`` are
    # unconfirmed priors (§5.3's own honesty note), while the λ̂ denominator's consumption is S8's by
    # scope. Recording a number derived from an invented constant would bake that constant into the
    # census the constant is supposed to be chosen FROM (the same refusal ``charter._shrinkage_weight``
    # makes for ``k``). The counts + the weapon axis are measurements; pressure is exactly
    # reconstructible from them offline for ANY candidate ``z_ref`` once the denominator is measured.
    #
    # Point-in-time: only arrivals with ``available_at <= observed_at`` are counted (the store's window
    # query), so a scenario that became available after this frame cannot enter it.
    #
    # ALL FOUR or NONE (like the cell axes and the charter census) and sparse (:data:`_SPARSE_KEYS`).
    #
    # 🔴 PROVENANCE, NOT CONTENT — a MEASURED correction to 설계 §8.3-1, which assigned every new
    # ``signal_*`` key to the content digest. That assignment assumed the value is frame-derived; it is
    # not. The census is read from a DURABLE plane that legitimately advances between two ticks of ONE
    # frozen frame (manage runs every ~5s against a ~30s scan window, so ~6 ticks re-process one frame;
    # the arrivals write is downstream of execution, so the first tick reads an empty plane and the
    # second reads its own rows — reproduced: 0 then 1). That is verbatim the criterion this file already
    # states for provenance ("read from DURABLE state that can legitimately change between the first
    # write of a decision and a crash-retry of the SAME decision_id"), and digesting it would turn every
    # position's first frame into a phantom ``DecisionJournalConflict`` — the exact flood the
    # ``tighten_stop`` no-effect suppression was added to stop. Consequence, stated plainly: the stored
    # census is the value read on the FIRST tick of a frame (a re-record is an idempotent no-op and never
    # overwrites it), i.e. up to one frame stale against a window of 100+ minutes, and an out-of-band
    # edit of these four columns is not caught by the digest.
    signal_same_count: Optional[int] = None
    signal_same_weapons: Optional[int] = None
    signal_opposite_count: Optional[int] = None
    signal_opposite_weapons: Optional[int] = None
    # ---- S8 excess judgment (2026-07-27) ----------------------------------------------------------
    # The verdicts the census fed THIS tick + the λ̂-implied expectations they were judged against.
    # PROVENANCE like the census (the expectation reads a durable plane that advances between two
    # ticks of one frozen frame) and INDEPENDENTLY sparse per direction: a side whose baseline was
    # unmeasurable journals nothing for that side (결측=판정 없음 — the absence IS the record).
    # Without these the S8 seam is durably unobservable (검수 S2): the expectation depends on the
    # run-compressed scan plane at that instant and cannot be reconstructed post-hoc, so §5.7's own
    # falsification test (반대압력 코호트 후속수익 비교) needs them journalled at decision time.
    # ---- S10 measurement cohort (2026-07-27) -----------------------------------------------------
    # The OLD judge's inputs, journalled so quant-A's required measurement (disagreement rate
    # between the conviction boolean and the outlook degree, P(conf>=0) calibration) is computable
    # POST-HOC — without them the cut-0.0 확정 could never run on real cohorts. Sparse pair
    # (delta+n_groups travel together), PROVENANCE like the other measurement keys.
    conviction_delta: Optional[float] = None
    conviction_n_groups: Optional[int] = None
    signal_same_excess: Optional[bool] = None
    signal_same_expected: Optional[float] = None
    signal_opposite_excess: Optional[bool] = None
    signal_opposite_expected: Optional[float] = None
    # ---- S9 outlook projection (2026-07-27) ------------------------------------------------------
    # The tick's composed PositionOutlook, projected to the three keys the hysteresis prior needs
    # (§6.3: 직전 tick 의 outlook 은 저널에서 읽는다 — 새 저장소 0). PROVENANCE and sparse: the
    # outlook derives from planes that advance between two ticks of one frozen frame (flow excess,
    # durable peak), so digesting it would make a benign re-record a phantom conflict. A record
    # without an outlook (no charter / pre-slice) keeps all three absent — byte-identical rows.
    # NOTE: mirrors ``lifecycle_after`` today (the production composer derives stage from the same
    # transition) — kept as its own key so the S10 hysteresis reader consumes the outlook triplet
    # as one unit without joining lifecycle semantics (both provenance; no digest risk).
    outlook_stage: Optional[str] = None
    outlook_conformance: Optional[float] = None
    outlook_revision: Optional[int] = None
    # ---- S3 barrier-bank suppression audit (2026-07-27) ------------------------------------------
    # ``"<character>|<predicts>|<approaching>|<barrier_id>"`` when the H1 approach judgment withheld
    # this tick's PROFIT_BARRIER_REJECTION bank; None otherwise. CONTENT (inside the digest, sparse):
    # it is a pure function of the frame's own tick inputs (closed H1 bars + level book at the
    # watermark), so a frozen frame re-record recomputes the identical value — no phantom-conflict
    # hazard, and a divergence IS a genuine one. Without this key the suppressed cohort (the exact
    # 검증 코호트 설계 §9 demands for the 82%/69% cell) would leave no durable trace (sensor-off,
    # 3채널 REFUTE 합류 finding).
    barrier_bank_suppressed: Optional[str] = None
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
    # False only when decoding a legacy payload with no typed suppression key. It permits the old
    # reason-only representation without rewriting/digesting a fact that was never stored.
    suppressed_action_verified: bool = field(default=False, compare=False)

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
        abstain_reasons = tuple(
            _require_text(value, "abstain reason") for value in self.abstain_reasons
        )
        object.__setattr__(self, "abstain_reasons", abstain_reasons)
        if self.suppressed_action is not None:
            try:
                original_action = ManageAction(
                    _require_text(self.suppressed_action, "suppressed_action")
                )
            except ValueError as exc:
                raise ValueError("suppressed_action must be a ManageAction value") from exc
            if original_action is ManageAction.HOLD:
                raise ValueError("suppressed_action must name the original non-HOLD action")
            if self.action != ManageAction.HOLD.value or self.route != "none":
                raise ValueError("suppressed_action requires final HOLD action and NONE route")
            expected = f"manual_only_suppressed:{original_action.value}"
            if self.reason != expected:
                raise ValueError("suppressed_action and reason must describe the same action")
            object.__setattr__(self, "suppressed_action", original_action.value)
        elif self.suppressed_action_verified and self.reason.startswith(
            "manual_only_suppressed:"
        ):
            raise ValueError("manual-only suppression reason requires suppressed_action")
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
        for name in ("lifecycle_before", "lifecycle_after"):
            value = getattr(self, name)
            if value is None:
                continue
            # Validate against the reducer's own enum: a forged/garbled state must not enter the
            # durable attribution plane (it would seed a later restart's ``prior``).
            object.__setattr__(self, name, LifecycleState(value).value)
        for name in ("transition_reason", "pending_effect_id", "pending_action", "resume_disposition"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _require_text(value, name))
        if self.pending_since is not None:
            _require_aware(self.pending_since, "pending_since")
        if self.protection_version is not None:
            if isinstance(self.protection_version, bool) or not isinstance(
                self.protection_version, int
            ):
                raise ValueError("protection_version must be an int when present")
            if self.protection_version < 0:
                raise ValueError("protection_version must be non-negative")
        self._normalize_expected_protection_topology()
        self._normalize_cell_axes()
        self._normalize_charter_census()
        if self.mark_basis is not None:
            if self.mark_basis not in MARK_BASES:
                raise ValueError(f"mark_basis must be one of {sorted(MARK_BASES)}")
            if self.mark_basis == SNAPSHOT_MARK_BASIS:
                # The snapshot mark is the implicit default; storing it explicitly would fork two byte
                # shapes for one meaning (a digest of the same decision would differ by presence).
                object.__setattr__(self, "mark_basis", None)
        self._normalize_signal_census()
        self._validate_signal_excess()
        self._validate_conviction_pair()
        self._validate_outlook()
        if self.lifecycle_before is not None and self.lifecycle_after is None:
            # A ``before`` without an ``after`` is an impossible transition record (the reducer always
            # produces an ``after``) — fail closed rather than persist a half transition.
            raise ValueError("lifecycle_before requires lifecycle_after")
        if self.transition_reason is not None and self.lifecycle_after is None:
            raise ValueError("transition_reason requires lifecycle_after")
        if (self.add_band_low is None) != (self.add_band_high is None):
            raise ValueError("add_band low/high must both be present or both absent")
        if (
            self.add_band_low is not None
            and self.add_band_high is not None
            and not self.add_band_low < self.add_band_high
        ):
            raise ValueError("add_band low must be below high")

    def _normalize_expected_protection_topology(self) -> None:
        topology = self.expected_protection_topology
        if topology is None:
            return
        if not isinstance(topology, tuple) or not topology:
            raise ValueError("expected protection topology must be a non-empty tuple")
        if not all(isinstance(item, ProtectionExpectationV1) for item in topology):
            raise ValueError("expected protection topology values are invalid")
        normalized = tuple(sorted(topology, key=lambda item: item.parent_client_order_id))
        parent_ids = tuple(item.parent_client_order_id for item in normalized)
        child_ids = tuple(item.protective_client_order_id for item in normalized)
        if len(parent_ids) != len(set(parent_ids)) or len(child_ids) != len(set(child_ids)):
            raise ValueError("expected protection topology parent and child ids must be unique")
        if (
            self.directive_action != "reduce"
            or self.directive_close_position is not False
            or self.directive_full_close is not False
            or self.directive_residual_quantity is None
            or self.directive_residual_quantity <= 0
        ):
            raise ValueError("expected protection topology requires a residual partial reduce")
        if abs(
            math.fsum(item.protected_quantity for item in normalized)
            - self.directive_residual_quantity
        ) > PROTECTION_QUANTITY_TOLERANCE:
            raise ValueError("expected protection topology quantity must equal the residual")
        object.__setattr__(self, "expected_protection_topology", normalized)

    def _normalize_charter_census(self) -> None:
        """Validate the S1 charter census — ALL FIVE or NONE, and every scalar usable.

        A half-recorded census is a wiring defect, not a partial label (the same rule the birth-cell
        axes follow): if a charter governed this decision, its digest AND its four normalizers are all
        knowable, and a record that carries some of them would silently poison the distribution the
        threshold rewiring is chosen from. ``rho`` may be exactly 0 (entry sitting on its invalidation
        boundary is degenerate but arithmetically real); the rest must be strictly positive.
        """
        names = (
            "charter_digest",
            "charter_kappa",
            "charter_rho",
            "charter_phi",
            "charter_floor_r",
        )
        present = [name for name in names if getattr(self, name) is not None]
        if present and len(present) != len(names):
            raise ValueError(
                "charter census must carry the digest and all four normalizers, or none"
            )
        if not present:
            return
        object.__setattr__(
            self, "charter_digest", _require_text(self.charter_digest, "charter_digest")
        )
        for name in ("charter_kappa", "charter_phi", "charter_floor_r"):
            object.__setattr__(
                self, name, _require_optional_positive(getattr(self, name), name)
            )
        object.__setattr__(
            self,
            "charter_rho",
            _require_optional_non_negative(self.charter_rho, "charter_rho"),
        )

    def _normalize_signal_census(self) -> None:
        """Validate the S7 signal census — ALL FOUR or NONE, counts non-negative, weapons <= count.

        A half-recorded census is a wiring defect, not a partial label (the rule the cell axes and the
        charter census already follow): if the plane answered for this tick it answered on both sides,
        and a record carrying some of the four would silently skew the distribution S8's thresholds are
        chosen from. ``weapons > count`` is arithmetically impossible (a distinct-value count over the
        same rows), so it can only come from a corrupted row or a hand-built record.
        """
        names = (
            "signal_same_count",
            "signal_same_weapons",
            "signal_opposite_count",
            "signal_opposite_weapons",
        )
        present = [name for name in names if getattr(self, name) is not None]
        if not present:
            return
        if len(present) != len(names):
            raise ValueError(
                "signal census must carry both sides' arrival and weapon counts, or none"
            )
        for name in names:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if self.signal_same_weapons > self.signal_same_count:
            raise ValueError("signal_same_weapons cannot exceed signal_same_count")
        if self.signal_opposite_weapons > self.signal_opposite_count:
            raise ValueError("signal_opposite_weapons cannot exceed signal_opposite_count")

    def _validate_conviction_pair(self) -> None:
        delta = self.conviction_delta
        n_groups = self.conviction_n_groups
        if (delta is None) != (n_groups is None):
            raise ValueError("conviction_delta and conviction_n_groups must be set together")
        if delta is None:
            return
        if (
            isinstance(delta, bool)
            or not isinstance(delta, (int, float))
            or not math.isfinite(delta)
            or not -1.0 <= float(delta) <= 1.0
        ):
            raise ValueError("conviction_delta must be finite in [-1, 1]")
        if isinstance(n_groups, bool) or not isinstance(n_groups, int) or n_groups < 0:
            raise ValueError("conviction_n_groups must be a non-negative int")

    def _validate_signal_excess(self) -> None:
        """S8 judgment fields: per-direction coupling (verdict <-> expectation travel together).

        A verdict exists ONLY where an expectation was measured (``flow_excess`` guarantees it), so a
        record carrying one without the other is a wiring defect, not a sparse state. Both directions
        are independent (one side's baseline can be unmeasurable alone), and the whole group requires
        the census: a judgment without its counts would be unauditable.
        """
        for verdict_name, expected_name in (
            ("signal_same_excess", "signal_same_expected"),
            ("signal_opposite_excess", "signal_opposite_expected"),
        ):
            verdict = getattr(self, verdict_name)
            expected = getattr(self, expected_name)
            if (verdict is None) != (expected is None):
                raise ValueError(f"{verdict_name} and {expected_name} must be set together")
            if verdict is None:
                continue
            if not isinstance(verdict, bool):
                raise ValueError(f"{verdict_name} must be a bool")
            if (
                isinstance(expected, bool)
                or not isinstance(expected, (int, float))
                or not math.isfinite(expected)
                or expected <= 0.0
            ):
                raise ValueError(f"{expected_name} must be a finite positive float")
            if self.signal_same_count is None:
                raise ValueError(f"{verdict_name} requires the signal census fields")

    def _validate_outlook(self) -> None:
        """S9 keys: conformance + revision travel together (the composed pair); stage is optional
        on top (the reducer can abstain on a composed tick). Types only — the composer already
        enforces ranges; the journal refuses impossible values so a corrupt row cannot seed a
        hysteresis prior."""
        conformance = self.outlook_conformance
        revision = self.outlook_revision
        if (conformance is None) != (revision is None):
            raise ValueError("outlook_conformance and outlook_revision must be set together")
        if conformance is None:
            if self.outlook_stage is not None:
                raise ValueError("outlook_stage requires the composed outlook keys")
            return
        if (
            isinstance(conformance, bool)
            or not isinstance(conformance, (int, float))
            or not math.isfinite(conformance)
            or not -1.0 <= float(conformance) <= 1.0
        ):
            raise ValueError("outlook_conformance must be finite in [-1, 1]")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValueError("outlook_revision must be a non-negative int")
        if self.outlook_stage is not None and (
            not isinstance(self.outlook_stage, str) or not self.outlook_stage
        ):
            raise ValueError("outlook_stage must be a non-empty string or None")

    def _normalize_cell_axes(self) -> None:
        """Validate + normalize the birth cell axes through the ``CellKey`` contract (or all-None).

        Delegating to :class:`~auto_trade.setup.edge.CellKey` is deliberate: it already owns the
        normalization (regime/style lowercased so a case variant cannot split one cell's history in
        two; strategy_id keeps its exact roster casing) and the side check. Re-implementing those rules
        here would be a second dialect that could drift from the calibration plane's cell identity
        (§3-J). ``ValueError`` on a half-labelled or malformed cell — a durable attribution row must
        never carry a forged cell that a later graduation/sizing read would trust.
        """
        axes = (
            self.cell_strategy_id,
            self.cell_regime,
            self.cell_side,
            self.cell_style,
        )
        if all(axis is None for axis in axes):
            return
        if any(axis is None for axis in axes):
            raise ValueError("cell axes must all be present or all absent")
        try:
            side = Side(self.cell_side)
        except ValueError as error:
            raise ValueError("cell_side must be a Side value") from error
        key = CellKey(
            strategy_id=self.cell_strategy_id,
            regime=self.cell_regime,
            side=side,
            style=self.cell_style,
        )
        object.__setattr__(self, "cell_strategy_id", key.strategy_id)
        object.__setattr__(self, "cell_regime", key.regime)
        object.__setattr__(self, "cell_side", key.side.value)
        object.__setattr__(self, "cell_style", key.style)


def _directive_summary(
    directive: Optional[ManageProtectiveDirective],
) -> Mapping[str, object]:
    """Flat execution-parameter summary of an assembled risk-reducing directive (or all-None).

    Every risk-reducing directive (Reduce / Flatten / Tighten / Rearm) carries the SAME two frozen
    parts — a :class:`~auto_trade.execution.models.ManagementApproval` and a
    :class:`~auto_trade.position.intent.BracketSupersede` — so the summary reads them uniformly and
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
    suppressed_action: Optional[ManageAction] = None,
    available_at: Optional[datetime] = None,
    lifecycle: Optional[LifecycleTransition] = None,
    pending: Optional[LifecyclePendingFacts] = None,
    cell_key: Optional[CellKey] = None,
    signal_flow: Optional[SignalFlowCensus] = None,
    signal_flow_excess: Optional[SignalFlowExcess] = None,
    outlook: Optional[PositionOutlook] = None,
    conviction_delta: Optional[float] = None,
    conviction_n_groups: Optional[int] = None,
    barrier_bank_suppressed: Optional[str] = None,
    expected_protection_topology: Optional[Tuple[ProtectionExpectationV1, ...]] = None,
    abstain_reasons: Tuple[str, ...] = (),
) -> ManageDecisionRecord:
    """Assemble the durable record for an elected manage decision (pure — no I/O, no recompute).

    Reads the frame identity (``frame_id`` / ``observed_at`` / ``position_version``), the elected +
    suppressed situations, the assembler ``reason``, the assembled directive's own parameters, the
    add-intent band, and the already-measured R coordinates. Every value is point-in-time (measured
    for this tick's decision); nothing is re-derived, so the record cannot encode future information.
    A directive and an add intent are mutually exclusive by construction upstream (an ADD produces no
    protective directive); if both are somehow present that is a wiring defect — fail closed.

    ``lifecycle`` / ``pending`` (M10) carry the reduced lifecycle transition and the durable pending
    provenance the app restored for this tick. Both ``None`` (a caller with no lifecycle facts) leaves
    every M10 field unset, and an unset field is omitted from the payload — so such a record is
    byte-identical to a pre-M10 one. ``lifecycle_before`` is taken from the transition (the restored
    prior), NOT from ``decision.lifecycle_before``, so the record attributes the transition the
    reducer actually performed even if a caller stamped the decision differently.

    ``cell_key`` (P2-D0-c) is the position's BIRTH attribution cell — the weapon/regime/side/style the
    exposure was opened under. ``None`` (a caller that cannot resolve it, e.g. the scenario row is gone
    or the pre-CellKey entry carried no birth regime) leaves all four axes unset, and an unset axis is
    omitted from the payload — so such a record is byte-identical to a pre-slice one. It is never
    guessed from the CURRENT market state: an unresolvable cell stays honestly absent.

    ``signal_flow`` (S7) is the position's arrival census over its charter signal window, already
    aggregated point-in-time by the store. ``None`` — no charter to own a window, an unwired plane, or a
    read that failed soft — leaves all four keys unset, and an unset key is omitted from the payload, so
    such a record is byte-identical to a pre-slice one. It is never estimated from the tick's reads: an
    unmeasured flow stays honestly absent.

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
    # S1 census: read off the frame's carried charter (a birth fact), never recomputed here — this
    # module derives nothing (see the module docstring's point-in-time contract).
    charter = frame.position.charter
    charter_digest_value = None if charter is None else charter_digest(charter)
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
        abstain_reasons=abstain_reasons,
        suppressed_action=(
            None if suppressed_action is None else suppressed_action.value
        ),
        suppressed_action_verified=True,
        directive_action=summary["directive_action"],
        directive_quantity=summary["directive_quantity"],
        directive_close_position=summary["directive_close_position"],
        directive_stop_price=summary["directive_stop_price"],
        directive_residual_quantity=summary["directive_residual_quantity"],
        directive_full_close=summary["directive_full_close"],
        expected_protection_topology=expected_protection_topology,
        add_planned_leg_id=None if add_intent is None else add_intent.planned_add_leg_id,
        add_band_low=None if add_intent is None else add_intent.add_band[0],
        add_band_high=None if add_intent is None else add_intent.add_band[1],
        lifecycle_before=(
            None
            if lifecycle is None or lifecycle.before is None
            else lifecycle.before.value
        ),
        lifecycle_after=None if lifecycle is None else lifecycle.after.value,
        transition_reason=None if lifecycle is None else lifecycle.transition_reason,
        pending_effect_id=None if pending is None else pending.pending_effect_id,
        pending_action=None if pending is None else pending.pending_action,
        pending_since=None if pending is None else pending.pending_since,
        protection_version=None if pending is None else pending.protection_version,
        resume_disposition=None if pending is None else pending.resume_disposition,
        charter_digest=None if charter is None else charter_digest_value,
        charter_kappa=None if charter is None else charter.kappa,
        charter_rho=None if charter is None else charter.rho,
        charter_phi=None if charter is None else charter.phi,
        charter_floor_r=None if charter is None else charter.floor_r,
        # Live decision frame: the price definition this tick judged on (the record's own
        # ``__post_init__`` folds the implicit snapshot-mark default back to absent).
        mark_basis=frame.mark_basis,
        signal_same_count=None if signal_flow is None else signal_flow.same_count,
        signal_same_weapons=None if signal_flow is None else signal_flow.same_weapons,
        signal_opposite_count=(
            None if signal_flow is None else signal_flow.opposite_count
        ),
        signal_opposite_weapons=(
            None if signal_flow is None else signal_flow.opposite_weapons
        ),
        signal_same_excess=(
            None if signal_flow_excess is None else signal_flow_excess.same_excess
        ),
        signal_same_expected=(
            None if signal_flow_excess is None else signal_flow_excess.expected_same
        ),
        signal_opposite_excess=(
            None if signal_flow_excess is None else signal_flow_excess.opposite_excess
        ),
        signal_opposite_expected=(
            None if signal_flow_excess is None else signal_flow_excess.expected_opposite
        ),
        outlook_stage=None if outlook is None else outlook.stage,
        outlook_conformance=None if outlook is None else outlook.conformance,
        outlook_revision=None if outlook is None else outlook.revision,
        conviction_delta=conviction_delta,
        conviction_n_groups=conviction_n_groups,
        barrier_bank_suppressed=barrier_bank_suppressed,
        cell_strategy_id=None if cell_key is None else cell_key.strategy_id,
        cell_regime=None if cell_key is None else cell_key.regime,
        cell_side=None if cell_key is None else cell_key.side.value,
        cell_style=None if cell_key is None else cell_key.style,
    )


def build_decision_context_snapshot(
    *,
    record: ManageDecisionRecord,
    decision: ManageDecision,
    evaluated_at: datetime,
    available_at: datetime,
    runtime_config_digest: str,
    frame: ManageFrame,
    adverse_flow_config: AdverseFlowConfig,
    firing_facts: Tuple[SituationFact, ...],
    flow_reads: FlowReads,
    flow_factor_evaluations: Tuple[FlowFactorEvaluation, ...],
    group_evidence: Mapping[ConvictionGroup, GroupEvidence],
    conviction: Conviction,
    producer_evaluations: Tuple[ProducerEvaluationBatchV1, ...] = (),
    resolver_replay_inputs: Optional[ResolverReplayInputsV1] = None,
    semantic_replay_input_json: Optional[str] = None,
    semantic_replay_code_digest: Optional[str] = None,
    semantic_replay_overlay_kind: str = "none",
    semantic_replay_overlay_input_json: Optional[str] = None,
    semantic_plan_digest: Optional[str] = None,
) -> DecisionContextSnapshotV1:
    """Project the exact DC1 decision inputs without re-reading or recomputing a source."""
    _require_aware(evaluated_at, "evaluated_at")
    _require_aware(available_at, "available_at")
    if record.decision_id != decision.decision_id:
        raise ValueError("record and decision identity differ")
    if record.observed_at != evaluated_at or frame.observed_at != evaluated_at:
        raise ValueError("record, frame, and context evaluated_at must match")
    if record.frame_id != frame.frame_id:
        raise ValueError("record and context frame identity differ")
    if available_at < record.available_at:
        raise ValueError("context available_at cannot precede its parent")
    if not decision.policy_version:
        raise ValueError("decision policy_version is required for a context snapshot")
    fact_snapshots = tuple(
        DecisionFactSnapshot(
            situation=fact.situation.value,
            observed_at=fact.observed_at,
            evidence_refs=fact.evidence_refs,
        )
        for fact in firing_facts
    )
    by_situation = {fact.situation: fact for fact in fact_snapshots}
    required = {decision.situation.value, *(item.value for item in decision.suppressed_situations)}
    if not required.issubset(by_situation):
        raise ValueError("elected/suppressed situations are not closed by firing_facts")
    elected = by_situation[decision.situation.value]
    if elected.evidence_refs != decision.evidence_refs:
        raise ValueError("elected evidence refs differ from the firing fact")
    resolved_factor_evaluations = validate_flow_factor_evaluations(
        frame, flow_reads, adverse_flow_config, flow_factor_evaluations
    )
    contributions = dict(conviction.contributions)
    group_snapshots = tuple(
        GroupEvidenceSnapshot(
            group_id=group.value,
            value=evidence.value,
            age_sec=evidence.age_sec,
            half_life_sec=evidence.half_life_sec,
            contribution=contributions.get(group.value),
        )
        for group, evidence in sorted(group_evidence.items(), key=lambda item: item[0].value)
    )
    return DecisionContextSnapshotV1(
        decision_id=decision.decision_id,
        evaluated_at=evaluated_at,
        available_at=available_at,
        runtime_config_digest=runtime_config_digest,
        policy_version=decision.policy_version,
        elected_evidence_refs=decision.evidence_refs,
        firing_facts=fact_snapshots,
        flow_reads=flow_reads,
        flow_factor_evaluations=resolved_factor_evaluations,
        group_evidence=group_snapshots,
        producer_evaluations=producer_evaluations,
        resolver_replay_inputs=resolver_replay_inputs,
        semantic_replay_input_json=semantic_replay_input_json,
        semantic_replay_code_digest=semantic_replay_code_digest,
        semantic_replay_overlay_kind=semantic_replay_overlay_kind,
        semantic_replay_overlay_input_json=semantic_replay_overlay_input_json,
        semantic_plan_digest=semantic_plan_digest,
        schema_version=(
            3
            if semantic_replay_input_json is not None
            else (2 if producer_evaluations else 1)
        ),
    )


def _flow_metric_payload(item: FlowMetricEvidence) -> Mapping[str, object]:
    return {
        "metric_id": item.metric_id,
        "status": item.status,
        "value": item.value,
        "sample_n": item.sample_n,
        "baseline_n": item.baseline_n,
        "minimum_n": item.minimum_n,
        "window_seconds": item.window_seconds,
        "window_start_epoch": item.window_start_epoch,
        "window_end_epoch": item.window_end_epoch,
        "support_start_epoch": item.support_start_epoch,
        "support_end_epoch": item.support_end_epoch,
        "available_at_epoch": item.available_at_epoch,
        "current_raw": item.current_raw,
        "lag_raw": item.lag_raw,
        "baseline_center": item.baseline_center,
        "baseline_scale": item.baseline_scale,
        "sample_digest": item.sample_digest,
        "missing_reason": item.missing_reason,
    }


def _context_payload(context: DecisionContextSnapshotV1) -> Mapping[str, object]:
    reads = context.flow_reads
    return {
        "schema_version": context.schema_version,
        "decision_id": context.decision_id,
        "evaluated_at": context.evaluated_at.isoformat(),
        "available_at": context.available_at.isoformat(),
        "runtime_config_digest": context.runtime_config_digest,
        "policy_version": context.policy_version,
        "elected_evidence_refs": list(context.elected_evidence_refs),
        "firing_facts": [
            {
                "situation": fact.situation,
                "observed_at": fact.observed_at.isoformat(),
                "evidence_refs": list(fact.evidence_refs),
            }
            for fact in context.firing_facts
        ],
        "flow_reads": {
            "oi_delta_z": reads.oi_delta_z,
            "price_change_frac": reads.price_change_frac,
            "taker_ratio_z": reads.taker_ratio_z,
            "taker_ratio_run_signed": reads.taker_ratio_run_signed,
            "funding_pct_rank": reads.funding_pct_rank,
            "source_status": reads.source_status,
            "source_reason": reads.source_reason,
            "evidence": [_flow_metric_payload(item) for item in reads.evidence],
        },
        "flow_factor_evaluations": [
            {
                "factor_id": item.factor_id,
                "state": item.state.value,
                "evidence_refs": list(item.evidence_refs),
                "reason": item.reason,
                "input_digest": item.input_digest,
            }
            for item in context.flow_factor_evaluations
        ],
        "group_evidence": [
            {
                "group_id": item.group_id,
                "value": item.value,
                "age_sec": item.age_sec,
                "half_life_sec": item.half_life_sec,
                "contribution": item.contribution,
            }
            for item in context.group_evidence
        ],
        "producer_evaluations": [
            {
                "schema_version": batch.schema_version,
                "producer_id": batch.producer_id,
                "producer_version": batch.producer_version,
                "input_digest": batch.input_digest,
                "evaluations": [
                    {
                        "schema_version": item.schema_version,
                        "predicate_id": item.predicate_id,
                        "situation": (
                            None if item.situation is None else item.situation.value
                        ),
                        "state": item.state.value,
                        "observed_at": item.observed_at.isoformat(),
                        "reason": item.reason,
                        "evidence_refs": list(item.evidence_refs),
                    }
                    for item in batch.evaluations
                ],
            }
            for batch in context.producer_evaluations
        ],
        "resolver_replay_inputs": (
            None
            if context.resolver_replay_inputs is None
            else {
                "schema_version": context.resolver_replay_inputs.schema_version,
                "degree_permits_alternate": context.resolver_replay_inputs.degree_permits_alternate,
                "risk_increase_conviction_permits": context.resolver_replay_inputs.risk_increase_conviction_permits,
                "time_axis_hold_permitted": context.resolver_replay_inputs.time_axis_hold_permitted,
                "realized_reduce_soften_permitted": context.resolver_replay_inputs.realized_reduce_soften_permitted,
                "p1_full_exit_overrides_protection_debt": context.resolver_replay_inputs.p1_full_exit_overrides_protection_debt,
                "manual_kill_overrides_degraded": context.resolver_replay_inputs.manual_kill_overrides_degraded,
                # 채점 모드 (schema 2): 억제된 결정을 v2 리플레이가 재현하려면 이 입력이 있어야 한다.
                "manage_mode": context.resolver_replay_inputs.manage_mode.value,
                "proposed_geometry": (
                    None
                    if context.resolver_replay_inputs.proposed_geometry is None
                    else {
                        "stop_price": context.resolver_replay_inputs.proposed_geometry.stop_price,
                        "take_profit_price": context.resolver_replay_inputs.proposed_geometry.take_profit_price,
                        "exit_fraction": context.resolver_replay_inputs.proposed_geometry.exit_fraction,
                        "add_band": (
                            None
                            if context.resolver_replay_inputs.proposed_geometry.add_band is None
                            else list(context.resolver_replay_inputs.proposed_geometry.add_band)
                        ),
                    }
                ),
                "lifecycle_before": (
                    None
                    if context.resolver_replay_inputs.lifecycle_before is None
                    else context.resolver_replay_inputs.lifecycle_before.value
                ),
                "lifecycle_after": (
                    None
                    if context.resolver_replay_inputs.lifecycle_after is None
                    else context.resolver_replay_inputs.lifecycle_after.value
                ),
            }
        ),
        "semantic_replay_input_json": context.semantic_replay_input_json,
        "semantic_replay_code_digest": context.semantic_replay_code_digest,
        "semantic_replay_overlay_kind": context.semantic_replay_overlay_kind,
        "semantic_replay_overlay_input_json": context.semantic_replay_overlay_input_json,
        "semantic_plan_digest": context.semantic_plan_digest,
    }


def serialize_decision_context(context: DecisionContextSnapshotV1) -> str:
    return json.dumps(
        _context_payload(context), sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def decision_context_digest(context: DecisionContextSnapshotV1) -> str:
    return hashlib.sha256(serialize_decision_context(context).encode("utf-8")).hexdigest()


def decision_context_semantic_digest(context: DecisionContextSnapshotV1) -> str:
    """Digest DC1 meaning while excluding the monotone observation/retry availability clock."""
    payload = dict(_context_payload(context))
    payload.pop("available_at", None)
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def deserialize_decision_context(encoded: str) -> DecisionContextSnapshotV1:
    payload = json.loads(encoded)
    reads_payload = payload["flow_reads"]
    flow_reads = FlowReads(
        oi_delta_z=reads_payload.get("oi_delta_z"),
        price_change_frac=reads_payload.get("price_change_frac"),
        taker_ratio_z=reads_payload.get("taker_ratio_z"),
        taker_ratio_run_signed=reads_payload.get("taker_ratio_run_signed"),
        funding_pct_rank=reads_payload.get("funding_pct_rank"),
        evidence=tuple(FlowMetricEvidence(**item) for item in reads_payload.get("evidence", ())),
        source_status=reads_payload.get("source_status", "direct"),
        source_reason=reads_payload.get("source_reason"),
    )
    producer_evaluations = []
    for batch_payload in payload.get("producer_evaluations", ()):
        evaluations = tuple(
            PredicateEvaluationV1(
                producer_id=batch_payload["producer_id"],
                producer_version=batch_payload["producer_version"],
                predicate_id=item["predicate_id"],
                situation=(
                    None
                    if item.get("situation") is None
                    else Situation(item["situation"])
                ),
                state=PredicateState(item["state"]),
                observed_at=datetime.fromisoformat(item["observed_at"]),
                input_digest=batch_payload["input_digest"],
                reason=item["reason"],
                evidence_refs=tuple(item["evidence_refs"]),
                schema_version=item.get("schema_version", 1),
            )
            for item in batch_payload["evaluations"]
        )
        facts = tuple(
            SituationFact(
                situation=item.situation,
                observed_at=item.observed_at,
                evidence_refs=item.evidence_refs,
            )
            for item in evaluations
            if item.state is PredicateState.FIRED and item.situation is not None
        )
        producer_evaluations.append(
            ProducerEvaluationBatchV1(
                producer_id=batch_payload["producer_id"],
                producer_version=batch_payload["producer_version"],
                input_digest=batch_payload["input_digest"],
                evaluations=evaluations,
                facts=facts,
                schema_version=batch_payload.get("schema_version", 1),
            )
        )
    resolver_payload = payload.get("resolver_replay_inputs")
    resolver_replay_inputs = None
    if resolver_payload is not None:
        geometry_payload = resolver_payload.get("proposed_geometry")
        resolver_replay_inputs = ResolverReplayInputsV1(
            degree_permits_alternate=resolver_payload["degree_permits_alternate"],
            risk_increase_conviction_permits=resolver_payload["risk_increase_conviction_permits"],
            time_axis_hold_permitted=resolver_payload["time_axis_hold_permitted"],
            realized_reduce_soften_permitted=resolver_payload["realized_reduce_soften_permitted"],
            p1_full_exit_overrides_protection_debt=resolver_payload["p1_full_exit_overrides_protection_debt"],
            manual_kill_overrides_degraded=resolver_payload["manual_kill_overrides_degraded"],
            proposed_geometry=(
                None
                if geometry_payload is None
                else ProposedGeometry(
                    stop_price=geometry_payload.get("stop_price"),
                    take_profit_price=geometry_payload.get("take_profit_price"),
                    exit_fraction=geometry_payload.get("exit_fraction"),
                    add_band=(
                        None
                        if geometry_payload.get("add_band") is None
                        else tuple(geometry_payload["add_band"])
                    ),
                )
            ),
            lifecycle_before=(
                None
                if resolver_payload.get("lifecycle_before") is None
                else LifecycleState(resolver_payload["lifecycle_before"])
            ),
            lifecycle_after=(
                None
                if resolver_payload.get("lifecycle_after") is None
                else LifecycleState(resolver_payload["lifecycle_after"])
            ),
            # 키가 없는 옛 행(판 1)은 정확히 그 시절의 값 = LATTICE 로 재수화된다(추정 아님 —
            # 그 코드에는 다른 모드가 존재하지 않았다).
            manage_mode=ManageMode(resolver_payload.get("manage_mode", ManageMode.LATTICE.value)),
            schema_version=resolver_payload.get("schema_version", 1),
        )
    return DecisionContextSnapshotV1(
        decision_id=payload["decision_id"],
        evaluated_at=datetime.fromisoformat(payload["evaluated_at"]),
        available_at=datetime.fromisoformat(payload["available_at"]),
        runtime_config_digest=payload["runtime_config_digest"],
        policy_version=payload["policy_version"],
        elected_evidence_refs=tuple(payload["elected_evidence_refs"]),
        firing_facts=tuple(
            DecisionFactSnapshot(
                situation=item["situation"],
                observed_at=datetime.fromisoformat(item["observed_at"]),
                evidence_refs=tuple(item["evidence_refs"]),
            )
            for item in payload["firing_facts"]
        ),
        flow_reads=flow_reads,
        flow_factor_evaluations=tuple(
            FlowFactorEvaluation(
                factor_id=item["factor_id"],
                state=FactorEvaluationState(item["state"]),
                evidence_refs=tuple(item["evidence_refs"]),
                reason=item["reason"],
                input_digest=item["input_digest"],
            )
            for item in payload["flow_factor_evaluations"]
        ),
        group_evidence=tuple(
            GroupEvidenceSnapshot(**item) for item in payload["group_evidence"]
        ),
        producer_evaluations=tuple(producer_evaluations),
        resolver_replay_inputs=resolver_replay_inputs,
        semantic_replay_input_json=payload.get("semantic_replay_input_json"),
        semantic_replay_code_digest=payload.get("semantic_replay_code_digest"),
        semantic_replay_overlay_kind=payload.get("semantic_replay_overlay_kind", "none"),
        semantic_replay_overlay_input_json=payload.get(
            "semantic_replay_overlay_input_json"
        ),
        semantic_plan_digest=payload.get("semantic_plan_digest"),
        schema_version=payload["schema_version"],
    )


# M10 keys are SPARSE: present in the payload only when set. A record without lifecycle/pending facts
# therefore serializes to the EXACT pre-M10 bytes, so (a) every already-committed row's stored
# ``payload_digest`` still validates under both durable formulas without a rewrite, and (b) the 09
# ledger's ``record_digest`` links stay resolvable across this schema addition.
#
# They are also OUTSIDE THE CONTENT DIGEST (:func:`_digest_payload`), exactly like ``available_at``:
# they are PROVENANCE about the tick's process state, not the decision's content. The reason is a
# hard identity constraint, not taste — ``decision_id`` folds frame + version + facts + action, but
# NOT process state, while several of these values are read from DURABLE state that can legitimately
# change between the first write of a decision and a crash-retry of the SAME decision_id:
#   * ``protection_version`` advances on any protection event (an arm on an ADD parent need not move
#     ``protected_quantity``, so the facts — hence the decision_id — can be unchanged);
#   * ``pending_*`` / ``resume_disposition`` / ``lifecycle_after`` flip the moment an exit effect is
#     claimed mid-frame (PROOF -> EXIT_PENDING) without bumping ``position_version``.
# Digesting them would turn those benign re-ticks into phantom ``DecisionJournalConflict`` floods —
# the same failure mode the ``tighten_stop`` no-effect suppression was added to stop. Excluded, a
# re-record is an idempotent no-op and the FIRST tick's provenance is kept (never overwritten).
# The trade, stated plainly: an out-of-band edit of these columns is not caught by the digest (the
# genuine decision CONTENT — situation/action/route/reason/R/directive/add — still is).
#
# The M10 subset that is PROVENANCE (excluded from the content digest — see :func:`_digest_payload`).
# Kept as its own tuple so a later sparse addition that IS content (e.g. the decision-time cell axes)
# is not silently dropped from the digest by sharing one list.
_PROVENANCE_KEYS: Tuple[str, ...] = (
    "lifecycle_before",
    "lifecycle_after",
    "transition_reason",
    "pending_effect_id",
    "pending_action",
    "pending_since",
    "protection_version",
    "resume_disposition",
    # S7 signal census — the SAME criterion, measured (see the field block): the census is read from a
    # durable plane that advances between two ticks of one frozen frame, so digesting it would make a
    # benign re-record a phantom conflict.
    "signal_same_count",
    "signal_same_weapons",
    "signal_opposite_count",
    "signal_opposite_weapons",
    # S8 excess judgment — derived from the census + the λ̂ plane (both advance between ticks).
    "signal_same_excess",
    "signal_same_expected",
    "signal_opposite_excess",
    "signal_opposite_expected",
    # S9 outlook projection — same criterion.
    "outlook_stage",
    "outlook_conformance",
    "outlook_revision",
    # S10 measurement cohort.
    "conviction_delta",
    "conviction_n_groups",
)

# P2-D0-c adds the four birth-cell axes to the SPARSE set (same lossless-addition reason) but NOT to
# ``_PROVENANCE_KEYS``: the cell is decision-time CONTENT (the weapon/regime/side/style the position was
# opened under, immutable for its whole life), so it stays inside the content digest — a decision
# re-recorded under a different owner is a genuine divergence, not benign process drift.
_SPARSE_KEYS: Tuple[str, ...] = (
    "lifecycle_before",
    "lifecycle_after",
    "transition_reason",
    "pending_effect_id",
    "pending_action",
    "pending_since",
    "protection_version",
    "resume_disposition",
    "cell_strategy_id",
    "cell_regime",
    "cell_side",
    "cell_style",
    # S1 charter census — CONTENT (inside the digest), same reasoning as the cell axes above.
    "charter_digest",
    "charter_kappa",
    "charter_rho",
    "charter_phi",
    "charter_floor_r",
    # Live decision frame basis — CONTENT (inside the digest): a pure function of the frame identity.
    "mark_basis",
    # S7 signal census — sparse like the rest, but PROVENANCE (see ``_PROVENANCE_KEYS`` above): it is
    # durable state that legitimately advances between two ticks of one frame.
    "signal_same_count",
    "signal_same_weapons",
    "signal_opposite_count",
    "signal_opposite_weapons",
    # S8 excess judgment — same criterion as the census it derives from (PROVENANCE).
    "signal_same_excess",
    "signal_same_expected",
    "signal_opposite_excess",
    "signal_opposite_expected",
    # S9 outlook projection — derived from the same advancing planes (PROVENANCE).
    "outlook_stage",
    "outlook_conformance",
    "outlook_revision",
    # S10 measurement cohort — the old judge's inputs (PROVENANCE, measurement-only).
    "conviction_delta",
    "conviction_n_groups",
    # S3 barrier-bank suppression — CONTENT (inside the digest): a pure function of the frame's own
    # tick inputs, so a frozen-frame re-record recomputes identically (no phantom conflict).
    "barrier_bank_suppressed",
    # Typed original action for PLAYBOOK_ONLY demotion. CONTENT, sparse for legacy compatibility.
    "suppressed_action",
    # P2-D0 exact multi-parent expectation — decision CONTENT, never provenance.
    "expected_protection_topology",
    # Per-entry management abstentions — CONTENT, omitted when empty for legacy byte identity.
    "abstain_reasons",
)


def _record_payload(record: ManageDecisionRecord) -> Mapping[str, object]:
    """Canonical jsonable mapping of a record (deterministic key set; byte-stable round-trip).

    The pre-M10 keys are always present; the M10 lifecycle/pending keys and the P2-D0-c birth-cell
    axes (:data:`_SPARSE_KEYS`) appear only when set, so an absent one is byte-indistinguishable from
    the older row shape.
    """
    payload = {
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
    for key in _SPARSE_KEYS:
        value = getattr(record, key)
        if value is None or (key == "abstain_reasons" and not value):
            continue
        if key == "expected_protection_topology":
            payload[key] = [
                {
                    "parent_client_order_id": item.parent_client_order_id,
                    "protective_client_order_id": item.protective_client_order_id,
                    "protected_quantity": item.protected_quantity,
                }
                for item in value
            ]
        else:
            payload[key] = value.isoformat() if isinstance(value, datetime) else value
    return payload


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
    # M10 provenance (:data:`_PROVENANCE_KEYS` — a STRICT SUBSET of the sparse keys) is excluded for the
    # same reason and, additionally, because several of its values are durable process state that can
    # change between a decision's first write and a crash-retry under the SAME decision_id — digesting
    # them would manufacture phantom conflicts. The other sparse keys (the decision-time cell axes) ARE
    # frame-derived content and stay INSIDE the digest.
    for key in _PROVENANCE_KEYS:
        payload.pop(key, None)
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
    pending_since_raw = payload.get("pending_since")
    topology_raw = payload.get("expected_protection_topology")
    return ManageDecisionRecord(
        available_at_verified=available_raw is not None,
        suppressed_action_verified="suppressed_action" in payload,
        # M10 sparse keys: absent -> None (a pre-M10 row, or a tick with no lifecycle/pending facts).
        lifecycle_before=payload.get("lifecycle_before"),
        lifecycle_after=payload.get("lifecycle_after"),
        transition_reason=payload.get("transition_reason"),
        pending_effect_id=payload.get("pending_effect_id"),
        pending_action=payload.get("pending_action"),
        pending_since=(
            None if pending_since_raw is None else datetime.fromisoformat(pending_since_raw)
        ),
        protection_version=payload.get("protection_version"),
        resume_disposition=payload.get("resume_disposition"),
        # P2-D0-c sparse cell axes: absent -> None (a pre-slice row, or a tick whose birth cell was
        # unresolvable). Never back-filled from the current market state on read.
        cell_strategy_id=payload.get("cell_strategy_id"),
        cell_regime=payload.get("cell_regime"),
        cell_side=payload.get("cell_side"),
        cell_style=payload.get("cell_style"),
        # S1 charter census: absent -> None (a pre-slice row, or a position with no charter).
        charter_digest=payload.get("charter_digest"),
        charter_kappa=payload.get("charter_kappa"),
        charter_rho=payload.get("charter_rho"),
        charter_phi=payload.get("charter_phi"),
        charter_floor_r=payload.get("charter_floor_r"),
        # Live decision frame basis: absent -> None (= the coherent snapshot's mark).
        mark_basis=payload.get("mark_basis"),
        # S7 signal census: absent -> None (a pre-slice row, or a tick with no measurable flow).
        signal_same_count=payload.get("signal_same_count"),
        signal_same_weapons=payload.get("signal_same_weapons"),
        signal_opposite_count=payload.get("signal_opposite_count"),
        signal_opposite_weapons=payload.get("signal_opposite_weapons"),
        # S8 excess judgment: absent -> None (a pre-slice row / an unmeasured side).
        signal_same_excess=payload.get("signal_same_excess"),
        signal_same_expected=payload.get("signal_same_expected"),
        signal_opposite_excess=payload.get("signal_opposite_excess"),
        signal_opposite_expected=payload.get("signal_opposite_expected"),
        # S9 outlook projection: absent -> None (a pre-slice row / no charter).
        outlook_stage=payload.get("outlook_stage"),
        outlook_conformance=payload.get("outlook_conformance"),
        outlook_revision=payload.get("outlook_revision"),
        # S10 measurement cohort: absent -> None (a pre-slice row).
        conviction_delta=payload.get("conviction_delta"),
        conviction_n_groups=payload.get("conviction_n_groups"),
        abstain_reasons=tuple(payload.get("abstain_reasons", ())),
        # S3 barrier-bank suppression audit: absent -> None (a pre-slice row / no suppression).
        barrier_bank_suppressed=payload.get("barrier_bank_suppressed"),
        expected_protection_topology=(
            None
            if topology_raw is None
            else tuple(
                ProtectionExpectationV1(
                    parent_client_order_id=item["parent_client_order_id"],
                    protective_client_order_id=item["protective_client_order_id"],
                    protected_quantity=item["protected_quantity"],
                )
                for item in topology_raw
            )
        ),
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
        suppressed_action=payload.get("suppressed_action"),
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
    "DecisionContextSnapshotV1",
    "DecisionFactSnapshot",
    "GroupEvidenceSnapshot",
    "ManageDecisionRecord",
    "build_decision_context_snapshot",
    "build_decision_record",
    "decision_context_digest",
    "decision_context_semantic_digest",
    "decision_record_digest",
    "deserialize_decision_context",
    "legacy_inclusive_record_digest",
    "deserialize_decision_record",
    "serialize_decision_record",
    "serialize_decision_context",
]
