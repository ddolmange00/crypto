"""The scan DENOMINATOR — one typed disposition per ``frame x strategy x side``, durably.

Why this plane exists (P2-D0 evidence-capture contract): every durable trace the bot left about a
scan tick was CONDITIONAL ON FIRING. ``infra/scenario_store`` keeps MATERIALIZED candidates,
``infra/decision_journal`` keeps manage decisions, and the funnel counters
(:class:`~auto_trade.app.types.SymbolScanOutcome`) are per-symbol aggregates that name no cell. So a
weapon that abstained, could not be evaluated, or whose geometry deferred left NOTHING identifiable
behind — the surviving record was selected on the outcome. Any threshold tuned on that record is
tuned on a censored sample: the cells that did not fire are exactly the counterfactual the tuning
needs, and they were the ones being dropped. This module is the missing denominator: for EVERY
active strategy, on BOTH sides, on EVERY frame, one of five typed dispositions is recorded —
``candidate`` / ``abstain`` / ``defer`` / ``reject`` / ``error``.

**Nothing here judges.** The disposition and its reason codes are the values the decision lane
already produced: the opinion's own ``disqualifiers`` (``strategy/requirements.py`` +
``strategy/confluence.py``), the materializer's own ``MaterializationResult.code``, or the isolated
exception type. :func:`classify_reasons` only SORTS those existing typed codes into the five-way
axis, and the FULL reason list is stored alongside — so a later consumer can re-derive its own axis
without any loss. The classification is a convenience view over the raw codes, never a replacement.

Point-in-time discipline (three clocks, same ordering rule as
:class:`~auto_trade.research.learn.events.EventEnvelope`):

* ``event_time``   = the frame's ``coherent_watermark`` — the market instant the evidence is coherent at.
* ``observed_at``  = the frame's ``captured_at`` — when the bot's frame existed.
* ``available_at`` = when this disposition was actually KNOWN (the producer reads its clock after the
  weapon loop finished, so it is never stamped earlier than the work that produced it).

``event_time <= observed_at <= available_at`` is enforced. No field in a record may be derived from
anything the frame did not already contain (the frame's ``frame_id`` IS its input fingerprint —
``observe/builder.py`` hashes the inputs into it), so there is no path for post-frame data to enter.

**Compression (the honest kind).** 6 symbols x 18 active weapons x 2 sides = 216 cell-observations
every 30s scan tick = ~622k/day, and a measured row costs ~500 B with both indexes, so one row per
cell-observation would be ~296 MiB/day for a plane whose overwhelming majority is a cell repeating
the SAME typed abstention for hours. So a non-firing cell is stored as a RUN: one row per unbroken
stretch of frames whose (disposition, reasons, regime, style, config/code/arsenal digest, capture
session) were identical, carrying the run's first/last frame + clocks + ``observation_count``. The
denominator is preserved EXACTLY — every frame in the span is covered by the run
(:meth:`SqliteScanDispositionStore.dispositions_at` reconstructs any frame's cell map) — while a
stable cell costs one row instead of thousands.

A cell whose weapon actually FIRED an opinion (``candidate`` / ``defer`` / ``reject`` after a
CANDIDATE opinion) is NEVER compressed: it carries per-frame identity (``opinion_id`` /
``scenario_id`` / ``input_digest`` / group scores) that a run cannot represent. Firing cells are the
rare, decision-relevant ones, so they are recorded one row per frame.

Three guards keep the compression from LYING (codex + quant REFUTE, 2026-07-26):

* **Adjacency.** A run may only be extended by an observation adjacent to its last one on the
  CAPTURE clock (``observed_at``, which advances once per scan tick). If the sink was down or a tick
  was lost, the gap exceeds ``max_observation_gap_seconds`` and a NEW run opens — a missing stretch
  stays visibly missing instead of being absorbed into a longer run.
* **Frame identity, not watermark identity.** Replay detection is keyed on ``frame_id``, never on
  ``event_time``. Two DISTINCT frames legitimately share a coherent watermark (the watermark is the
  minimum over source event times, so it is quantized by the coarsest field bucket while the scan
  cadence is 30s), and an earlier design discarded those as "duplicates" — silently deleting real
  observations in the common live case. A replayed frame whose payload DIVERGES from what was stored
  is counted as a conflict, never ignored.
* **Deployment identity.** ``arsenal_digest`` (the normalized active-spec surface: parameters,
  regimes, sides, detectors, requirements) and ``capture_session_id`` (this process's capture
  session) are part of run identity, because ``RuntimeConfig.digest`` covers neither. A redeploy or
  restart therefore opens fresh runs instead of letting one run span two different arsenals.

**Evidence sample vs. observation count.** For a compressed run the evidence columns are prefixed
``first_`` and are a SINGLE sample (the run's opening frame), while ``observation_count`` is N.
Consumer contract: weight FREQUENCY by ``observation_count``, but treat ``first_group_scores`` /
``first_detection_count`` / ``first_detail`` as n=1 — averaging them as if they described N frames
is wrong. Firing cells are uncompressed, so for them sample and count coincide (N=1).

As-of reads (:meth:`SqliteScanDispositionStore.dispositions_at`) return a NARROWED projection
(:class:`ScanDispositionAsOf`) carrying only what was knowable at the requested instant: the run row
itself holds ``last_*`` / ``observation_count`` describing frames that may be in the FUTURE relative
to that instant, so handing the row out as-of ``t`` would be a lookahead leak.

Placement: the learning-evidence plane owns its own stores (``learn/calibration.py``,
``learn/exit_review.py``, ``learn/graduation_proposals.py``), and this one gets a DEDICATED sqlite
file. It is by far the highest-volume writer in the tree; putting it in ``learning.sqlite3`` would
make it contend with the decision journal / event ledger / exit reviews, and in ``runtime.sqlite3``
it would contend with execution truth on the manage tick's critical write lock. Same
subordinate-plane discipline as the other observation sinks: WAL, short connect timeout, fresh
connection per op, ``BEGIN IMMEDIATE`` writes with a rollback guard, idempotent replay.

Timestamps are REAL epoch seconds (UTC), never ISO strings — the same convention as
``infra/flow_observations`` and ``infra/observation_snapshots``. A consumer joining this plane to an
ISO-string plane must convert explicitly; an exact-equality join across the two representations is
invalid.

Unmeasured after deployment (deliberately NOT pre-solved here — no speculative code): the live
reason-transition rate (hence the real row volume and whether any retention/reaper is ever needed),
and the cost of the per-frame ``MAX(seq) GROUP BY`` open-run lookup on a large table. Both are
measurements, and the completeness counters on the scan report are the instrument.

Read by NOTHING on a decision path — a pure durable evidence sink.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
import uuid
from dataclasses import dataclass, field, fields as dataclass_fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

from auto_trade.setup.materializer import MaterializationAction
from auto_trade.strategies.evaluator import DETECTOR_CONFIGURATION_ERROR_PREFIX
from auto_trade.strategies.models import Side
from auto_trade.strategies.spec import StrategySpec
from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    install_capture_receipt_schema,
    read_capture_receipt,
    record_capture_receipt,
)
from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.research.learn.capture_completeness import CaptureExpectation


# Subordinate-plane discipline (same as the flow / observation-summary sinks): this plane is never on
# the tick's critical path, so its connect timeout is short and the caller fails soft under any
# residual contention rather than stalling a scan tick.
_CONNECT_TIMEOUT_SECONDS = 1.0

# Maximum capture-clock gap between two observations of the same cell that may still share one run.
# The composition root injects the RESOLVED scan cadence x this headroom; the default here is the V3
# default cadence (``app/types.DEFAULT_SCAN_INTERVAL_SECONDS`` = 30s — not imported, the learn plane
# must not depend on the app layer, and bootstrap passes the live dial so the two cannot drift) plus
# 50% jitter headroom, i.e. a single lost tick (60s apart) already breaks the run.
#
# The error direction is deliberate: too TIGHT only costs rows (a new run opens where one would have
# served), while too LOOSE hides a lost frame inside a longer run — so the tolerance sits on the
# tight side of "one cadence".
DEFAULT_MAX_OBSERVATION_GAP_SECONDS = 45.0

# Declared semantic version of the CLASSIFICATION contract below (the five-way axis + the reason
# prefix tables). Bump ONLY when a change alters what a stored disposition means — a cosmetic edit
# must not invalidate the accumulated denominator (the same reason ``learn/calibration.py`` declares
# a semantic ``_CODE_DIGEST`` instead of hashing its own file bytes).
# v2 (2026-09-04): the primary-reason tiebreak moved from the alphabet to causal rank
# (``_CONSEQUENCE_REASONS``), so the same reason set can now yield a different stored ``reason``.
# That is a change in what a stored row MEANS, which is exactly what this digest exists to mark: a
# consumer comparing v1 and v2 rows on ``reason`` must weight them separately, and the run identity
# (``_same_fact``) carries the digest so v1 runs are closed rather than silently extended under the
# new contract. The five-way disposition axis itself is unchanged between v1 and v2.
CLASSIFIER_CODE_DIGEST = "scan-disposition-v2"

# Bound on the free-text detail carried for an isolated weapon failure. The typed reason code is the
# dedup key; the exception message is diagnostic only, so it is capped to keep rows small (a
# pathological message must not fatten the plane).
_MAX_DETAIL_TEXT = 240


class ScanDisposition(str, Enum):
    """The five-way scan disposition axis (P2-D0 §4.1).

    * ``CANDIDATE`` — the weapon fired and the materializer produced a scenario.
    * ``ABSTAIN``   — the weapon was evaluated and declined (evidence judgment).
    * ``DEFER``     — the bot could NOT judge this frame (data missing / stale / geometry not yet
      available); retryable on a later frame.
    * ``REJECT``    — structurally impossible for this cell (side not supported, contract mismatch);
      no data and no market state could make it a candidate.
    * ``ERROR``     — the cell could not be evaluated at all (isolated exception, no opinion).
    """

    CANDIDATE = "candidate"
    ABSTAIN = "abstain"
    DEFER = "defer"
    REJECT = "reject"
    ERROR = "error"


# Reasons this module itself supplies for the cells no decision-lane code can name: an isolated
# weapon exception, an evaluator that returned fewer opinions than sides, and a frame that died
# after capture (so the whole symbol's denominator is recorded as error rather than vanishing).
WEAPON_ERROR_REASON_PREFIX = "weapon_error:"
FRAME_ERROR_REASON_PREFIX = "frame_error:"
OPINION_NOT_PRODUCED_REASON = "opinion_not_produced"

# Reason codes whose meaning is "this cell could not be evaluated" — a fault, not a judgment. The
# producer-supplied codes are listed too so that re-classifying a STORED reason set yields the same
# disposition the producer stored (a consumer must never disagree with the row it is reading).
EVALUATION_ERROR_REASON_PREFIXES: Tuple[str, ...] = (
    DETECTOR_CONFIGURATION_ERROR_PREFIX,
    WEAPON_ERROR_REASON_PREFIX,
    FRAME_ERROR_REASON_PREFIX,
    OPINION_NOT_PRODUCED_REASON,
)

# Codes that make the cell STRUCTURALLY impossible, not merely unpersuasive on this frame. They rank
# ABOVE the data-unusable class — "this weapon cannot trade this side at all" dominates "a required
# field was stale" — and grading them as abstentions put a permanent 18-cells-per-tick bias into the
# abstain bucket (codex S1). Ranking also fixes the PRIMARY reason: a structural code wins over an
# alphabetically-earlier evidence code, so the cell is not mislabelled "no evidence" (quant S1).
# ``unsupported_side`` is the strategy spec's own declaration (``strategy/evaluator.py``); the
# materialization boundary's structural refusals arrive as ``MaterializationAction.REJECT`` instead.
STRUCTURAL_REJECT_REASONS: Tuple[str, ...] = ("unsupported_side",)

# Typed reason codes whose meaning is "the required INPUT was not usable on this frame" — the bot
# could not judge, so the cell DEFERs (retryable) rather than abstaining (a judgment it never made).
# Every prefix here is produced verbatim by ``strategy/requirements.py``; grouping them is the only
# thing this module does.
DATA_UNUSABLE_REASON_PREFIXES: Tuple[str, ...] = (
    "required_field_missing:",
    "required_field_quality:",
    "required_field_source:",
    "required_field_type:",
    "required_field_event_time_missing:",
    "required_field_event_time_invalid:",
    "required_field_event_stale:",
    "required_field_receive_time_invalid:",
    "required_field_receive_stale:",
    "required_candles_insufficient:",
    "required_candles_time_invalid:",
    "required_candles_stale:",
    # ``candle_cadence_errors`` codes (gapped / duplicated / misordered / ...) ride in as
    # ``required_candles_<error>:<timeframe>``; the shared prefix covers every member.
    "required_candles_",
)

# Severity order of the classification table: a fault beats a structural impossibility beats an
# unusable input beats a judgment. Evaluated top-down; the first class with a match wins, and its
# lexicographically-first code becomes the primary reason (deterministic dedup key).
_REASON_CLASSES: Tuple[Tuple[ScanDisposition, Tuple[str, ...]], ...] = (
    (ScanDisposition.ERROR, EVALUATION_ERROR_REASON_PREFIXES),
    (ScanDisposition.REJECT, STRUCTURAL_REJECT_REASONS),
    (ScanDisposition.DEFER, DATA_UNUSABLE_REASON_PREFIXES),
)

# Codes that are CONSEQUENCES of another code in the same set rather than causes of their own.
# ``strategy/confluence.py`` appends both whenever a side ends with no usable detection, so a cell
# whose detectors found nothing — or whose roster was skipped entirely — reports them by
# construction. Ranking them last stops them from taking the label away from the reason the cell was
# actually in that state. 2026-09-03 live evidence for why this matters: over 24h, 91,574 of 349,638
# cell-observations (26%) carried ``regime_not_allowed`` alongside ``missing_required_evidence``, and
# because the tiebreak was the alphabet ("m" < "r") every one of them was filed as "no evidence" —
# ``regime_not_allowed`` did not appear as the primary reason of a single row in the whole plane.
#
# This is a TIEBREAK INSIDE the winning class, never a re-classification: the five-way axis is still
# chosen by ``_REASON_CLASSES`` alone, so no cell changes disposition because of this table.
_CONSEQUENCE_REASONS: Tuple[str, ...] = (
    "missing_required_evidence",
    "no_usable_detection",
)


def _primary_reason_rank(code: str) -> Tuple[int, str]:
    """Sort key selecting the most CAUSAL code of a class: consequences last, then alphabetical."""
    try:
        consequence_rank = _CONSEQUENCE_REASONS.index(code)
    except ValueError:
        return (0, code)
    return (1 + consequence_rank, code)

_MATERIALIZATION_DISPOSITIONS: Mapping[MaterializationAction, ScanDisposition] = MappingProxyType(
    {
        MaterializationAction.MATERIALIZED: ScanDisposition.CANDIDATE,
        MaterializationAction.DEFER: ScanDisposition.DEFER,
        MaterializationAction.REJECT: ScanDisposition.REJECT,
    }
)


def disposition_for_materialization(action: MaterializationAction) -> ScanDisposition:
    """The disposition a fired opinion's materialization outcome lands in (total over the enum)."""
    try:
        return _MATERIALIZATION_DISPOSITIONS[action]
    except KeyError:  # a new MaterializationAction must be classified explicitly, never guessed
        raise ValueError(f"unclassified materialization action: {action}") from None


def classify_reasons(reasons: Iterable[str]) -> Tuple[ScanDisposition, str]:
    """Sort a cell's own typed reason codes into ``(disposition, primary reason)``.

    Unknown codes (every weapon-specific disqualifier) fall to ``ABSTAIN``: the weapon was evaluated
    and declined. That default loses nothing — the caller stores the FULL reason list beside the
    axis, so a consumer can re-classify any code this table does not yet name.

    Within the winning class the primary reason is the most CAUSAL code (:func:`_primary_reason_rank`
    — the two generic evidence consequences rank last), and the alphabet only breaks the remaining
    tie, so the choice stays deterministic and independent of input order (it is part of the run
    dedup key).
    """
    codes = sorted({str(reason).strip() for reason in reasons if str(reason).strip()})
    if not codes:
        raise ValueError("classification requires at least one typed reason")
    for disposition, prefixes in _REASON_CLASSES:
        matched = [code for code in codes if code.startswith(prefixes)]
        if matched:
            return disposition, min(matched, key=_primary_reason_rank)
    return ScanDisposition.ABSTAIN, min(codes, key=_primary_reason_rank)


def _normalize(value: object) -> object:
    """Canonicalize a spec value for hashing (enums -> value, sets -> sorted, dataclass -> dict)."""
    if isinstance(value, Enum):
        return _normalize(value.value)
    if isinstance(value, (frozenset, set)):
        return sorted(_canonical_json(_normalize(item)) for item in value)
    if isinstance(value, Mapping):
        return {str(key): _normalize(item) for key, item in sorted(value.items())}
    if isinstance(value, (tuple, list)):
        return [_normalize(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: _normalize(getattr(value, item.name))
            for item in dataclass_fields(value)
        }
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("spec values must be finite")
    return value


def arsenal_digest(specs: Iterable[StrategySpec]) -> str:
    """Fingerprint the ACTIVE strategy surface a frame was judged by.

    ``RuntimeConfig.digest`` covers mode / symbols / strategy ids / numeric dials — it does NOT cover
    a weapon's parameters, allowed regimes, supported sides, detector set or observation requirements
    (quant S1). Without this digest one run could silently span two different arsenals, so a later
    consumer would attribute observations to a configuration that never produced them. The whole spec
    is normalized (enums, sets, nested requirement dataclasses) and hashed, so any declared change
    breaks the run.
    """
    payload = [_normalize(spec) for spec in sorted(specs, key=lambda item: item.strategy_id)]
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def new_capture_session_id() -> str:
    """A fresh identity for one process's capture session (part of run identity).

    A restart or redeploy can change weapon LOGIC without changing any declared value, so neither
    ``RuntimeConfig.digest`` nor :func:`arsenal_digest` would notice. Binding runs to the capture
    session means a run never spans two processes: the cost is one row per cell per boot (~216 rows,
    ~81 KB), and the gain is that no run can attribute observations across a redeploy.
    """
    return uuid.uuid4().hex[:16]


def scan_capture_expectation_digest(
    records: Sequence["ScanDispositionRecord"], *, expected: int
) -> str:
    """Fingerprint the exact producer batch expected by one source transaction."""

    payload = {
        "expected": expected,
        "records": [_normalize(record) for record in records],
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _text(value: str, name: str) -> str:
    normalized = str(value).strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")


def _epoch(value: datetime, name: str) -> float:
    _aware(value, name)
    return value.timestamp()


def _instant(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class ScanDispositionRecord:
    """One cell's disposition on one frame — the atom of the scan denominator.

    Every field is a value the decision lane already produced on this frame. ``reasons`` is the
    complete typed reason set (the opinion's disqualifiers, the materializer's code, or the isolated
    exception's type); ``reason`` is the primary one :func:`classify_reasons` selected. ``regime`` and
    ``style`` are carried because they are two of the four learning-cell axes
    (``CellKey(strategy_id, regime, side, style)``) and neither is reconstructible after the frame is
    gone. ``group_scores`` is the opinion's own evidence-group scoring, verbatim.
    """

    symbol: str
    frame_id: str
    strategy_id: str
    side: Side
    style: str
    regime: str
    disposition: ScanDisposition
    reason: str
    reasons: Tuple[str, ...]
    event_time: datetime
    observed_at: datetime
    available_at: datetime
    config_digest: str
    code_digest: str
    arsenal_digest: str
    capture_session_id: str
    opinion_fired: bool = False
    opinion_id: Optional[str] = None
    scenario_id: Optional[str] = None
    input_digest: Optional[str] = None
    detection_count: int = 0
    group_scores: Mapping[str, float] = field(default_factory=dict)
    detail: Mapping[str, str] = field(default_factory=dict)
    #: Near-miss census (2026-09-06): detector_id -> the first guard that stopped it THIS frame
    #: (``StrategyOpinion.detector_abstentions``). Per-frame evidence, not run identity: the store
    #: COUNTS it per run (``near_miss_json``) so a compressed run keeps every frame's reason.
    near_miss: Mapping[str, str] = field(default_factory=dict)
    #: Threshold-margin census (2026-09-07): detector_id -> how far THIS frame was from the dial the
    #: guard named in ``near_miss`` compared against (1.0 = the edge). Only guards that HAVE a dial
    #: state one, so these keys are a subset of ``near_miss``'s. The store BINS it per run
    #: (``near_miss_margin_json``) — the raw ratio is per-frame and a run can only keep counts.
    near_miss_margin: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        for name in (
            "frame_id",
            "strategy_id",
            "style",
            "regime",
            "reason",
            "config_digest",
            "code_digest",
            "arsenal_digest",
            "capture_session_id",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        if not isinstance(self.disposition, ScanDisposition):
            raise ValueError("disposition must be a ScanDisposition")
        reasons = tuple(sorted({_text(value, "reason") for value in self.reasons}))
        if not reasons:
            raise ValueError("reasons must carry at least one typed code")
        if self.reason not in reasons:
            raise ValueError("primary reason must be one of the recorded reasons")
        object.__setattr__(self, "reasons", reasons)

        for name in ("event_time", "observed_at", "available_at"):
            _aware(getattr(self, name), name)
        if not self.event_time <= self.observed_at <= self.available_at:
            raise ValueError(
                "clock order must satisfy event_time <= observed_at <= available_at"
            )

        if not isinstance(self.opinion_fired, bool):
            raise ValueError("opinion_fired must be a bool")
        # A fired cell is the only one that can carry per-frame opinion identity, and the only one
        # whose disposition came from the materialization boundary.
        if self.opinion_fired:
            if self.disposition not in (
                ScanDisposition.CANDIDATE,
                ScanDisposition.DEFER,
                ScanDisposition.REJECT,
            ):
                raise ValueError("a fired opinion cannot abstain or error")
            if self.opinion_id is None:
                raise ValueError("a fired opinion must carry its opinion_id")
        else:
            if self.scenario_id is not None:
                raise ValueError("only a fired opinion can carry a scenario_id")
        if self.disposition is ScanDisposition.CANDIDATE:
            if not self.opinion_fired:
                raise ValueError("a candidate disposition requires a fired opinion")
            if self.scenario_id is None or self.input_digest is None:
                raise ValueError("a candidate must carry its scenario identity")
        for name in ("opinion_id", "scenario_id", "input_digest"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _text(value, name))

        if isinstance(self.detection_count, bool) or not isinstance(self.detection_count, int):
            raise ValueError("detection_count must be an int")
        if self.detection_count < 0:
            raise ValueError("detection_count must be non-negative")

        scores = {}
        for key, value in dict(self.group_scores).items():
            name = _text(key, "group score key")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("group score values must be numeric")
            numeric = float(value)
            if not math.isfinite(numeric):
                raise ValueError("group score values must be finite")
            scores[name] = numeric
        object.__setattr__(self, "group_scores", MappingProxyType(scores))

        detail = {}
        for key, value in dict(self.detail).items():
            detail[_text(key, "detail key")] = str(value)[:_MAX_DETAIL_TEXT]
        object.__setattr__(self, "detail", MappingProxyType(detail))

        margins = {}
        for key, value in dict(self.near_miss_margin).items():
            detector_id = _text(key, "near_miss_margin detector_id")
            # A margin is the distance from the dial of the guard named in ``near_miss``; without
            # that reason it belongs to no guard, so it is refused rather than filed under a
            # fabricated key (the bin map is keyed by reason).
            if detector_id not in self.near_miss:
                raise ValueError("near_miss_margin covers a detector with no near_miss reason")
            numeric = (
                float(value)
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                else None
            )
            if numeric is None or not math.isfinite(numeric):
                raise ValueError("near_miss_margin values must be a finite number")
            margins[detector_id] = numeric
        object.__setattr__(self, "near_miss_margin", MappingProxyType(margins))

    @property
    def cell(self) -> Tuple[str, str, str]:
        """The denominator cell this record covers: ``(symbol, strategy_id, side)``."""
        return (self.symbol, self.strategy_id, self.side.value)

    @property
    def compressible(self) -> bool:
        """Whether consecutive identical observations of this cell may share one run row.

        A FIRED cell is never compressible: ``opinion_id`` / ``scenario_id`` / ``input_digest`` /
        group scores are per-frame identity a run cannot represent.
        """
        return not self.opinion_fired

    @property
    def reasons_json(self) -> str:
        return _canonical_json(list(self.reasons))


@dataclass(frozen=True)
class ScanDispositionAsOf:
    """What a cell's disposition WAS at one frame instant — the point-in-time projection.

    Deliberately narrower than :class:`ScanDispositionRun`: it omits ``last_*`` and
    ``observation_count``, which describe how long the run turned out to last and therefore encode
    frames AFTER the requested instant (codex S0 — returning them as-of ``t`` is a lookahead leak).
    Every field here was already true at ``t``: the run had opened (``first_*`` clocks are at or
    before ``t``) and its evidence sample is the opening frame's.
    """

    seq: int
    symbol: str
    strategy_id: str
    side: Side
    style: str
    regime: str
    disposition: ScanDisposition
    reason: str
    reasons: Tuple[str, ...]
    opinion_fired: bool
    first_frame_id: str
    first_event_time: datetime
    first_observed_at: datetime
    first_available_at: datetime
    config_digest: str
    code_digest: str
    arsenal_digest: str
    capture_session_id: str
    first_opinion_id: Optional[str]
    first_scenario_id: Optional[str]
    first_input_digest: Optional[str]
    first_detection_count: int
    first_group_scores: Mapping[str, float]
    first_detail: Mapping[str, str]
    #: detector_id -> {reason: frames} accumulated over the run (``None`` column on legacy rows
    #: reads as an empty mapping = 미계측, never as "no near miss").
    near_miss: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    #: detector_id -> {reason: {margin bin: frames}} accumulated over the run — the same frames as
    #: ``near_miss`` restricted to the guards that HAVE a dial, bucketed by distance from it
    #: (:data:`NEAR_MISS_MARGIN_BINS`). Legacy/absent column reads as an empty mapping = 미계측.
    near_miss_margin: Mapping[str, Mapping[str, Mapping[str, int]]] = field(default_factory=dict)

    @property
    def cell(self) -> Tuple[str, str, str]:
        return (self.symbol, self.strategy_id, self.side.value)


@dataclass(frozen=True)
class ScanDispositionRun:
    """One persisted run — an unbroken stretch of frames in which a cell's disposition held.

    ``observation_count`` is the number of distinct frames covered (1 for a firing cell, which is
    never compressed). ``first_*`` / ``last_*`` bound the span. The ``first_``-prefixed evidence
    fields are a SINGLE sample from the opening frame, NOT a summary of the N frames: weight
    frequency by ``observation_count``, but treat the evidence sample as n=1.
    """

    seq: int
    symbol: str
    strategy_id: str
    side: Side
    style: str
    regime: str
    disposition: ScanDisposition
    reason: str
    reasons: Tuple[str, ...]
    opinion_fired: bool
    first_frame_id: str
    first_event_time: datetime
    first_observed_at: datetime
    first_available_at: datetime
    last_frame_id: str
    last_event_time: datetime
    last_observed_at: datetime
    last_available_at: datetime
    observation_count: int
    config_digest: str
    code_digest: str
    arsenal_digest: str
    capture_session_id: str
    first_opinion_id: Optional[str]
    first_scenario_id: Optional[str]
    first_input_digest: Optional[str]
    first_detection_count: int
    first_group_scores: Mapping[str, float]
    first_detail: Mapping[str, str]
    #: detector_id -> {reason: frames} accumulated over the run (``None`` column on legacy rows
    #: reads as an empty mapping = 미계측, never as "no near miss").
    near_miss: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    #: detector_id -> {reason: {margin bin: frames}} accumulated over the run — the same frames as
    #: ``near_miss`` restricted to the guards that HAVE a dial, bucketed by distance from it
    #: (:data:`NEAR_MISS_MARGIN_BINS`). Legacy/absent column reads as an empty mapping = 미계측.
    near_miss_margin: Mapping[str, Mapping[str, Mapping[str, int]]] = field(default_factory=dict)

    @property
    def cell(self) -> Tuple[str, str, str]:
        return (self.symbol, self.strategy_id, self.side.value)


@dataclass(frozen=True)
class BaselineArrivalRate:
    """How often a ``(symbol, regime, side)`` cell group FIRED over a window — the λ̂ denominator (S7).

    설계 §5.3: "지속 발화" may not be a hard-coded count, because one symbol legitimately fires ten
    times more often than another and one regime more than another. The base rate that normalizes it is
    already collected HERE (this plane exists to be the scan denominator), so this is a pure READ of it:
    the numerator (``candidate_count``) and the coverage the numerator was measured over
    (``observation_count`` — cell-observations, i.e. frames × reporting weapons), plus the same pair for
    the OTHER symbols in the same regime and side (``peer_*``), which is the cross-symbol prior a
    shrinkage estimate needs when one symbol's own sample is thin.

    **It judges nothing and combines nothing.** The shrinkage constant ``k`` and the z reference are
    UNCONFIRMED priors (§5.3's own note) and choosing either here would bake it into the measurement it
    is supposed to be chosen from — the same refusal ``manage/charter._shrinkage_weight`` makes. So this
    record hands over raw counts and a rate; S8 owns the combination (§8.2).

    ``rate_per_second`` is ``None`` when nothing was observed at all: a zero-sample window means the
    rate is UNKNOWN, not zero, and the difference decides whether a consumer may act (§5.3: "표본이
    아예 없으면 pressure = None → abstain").
    """

    symbol: str
    side: Side
    regime: str
    window_start: datetime
    window_end: datetime
    # EFFECTIVE (window-pro-rated) counts — fractional under run compression (S8 선행 봉합): a run
    # contributes observation_count x |span ∩ window| / |span|, so a compressed run straddling the
    # window edge contributes its inside fraction only. Whole-window rows stay integral.
    candidate_count: float
    observation_count: float
    strategy_count: int
    peer_candidate_count: float
    peer_observation_count: float
    peer_symbol_count: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(self, "regime", _text(self.regime, "regime"))
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        _aware(self.window_start, "window_start")
        _aware(self.window_end, "window_end")
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be after window_start")
        for name in ("strategy_count", "peer_symbol_count"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        for name in (
            "candidate_count",
            "observation_count",
            "peer_candidate_count",
            "peer_observation_count",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be a finite non-negative number")

    @property
    def window_seconds(self) -> float:
        return (self.window_end - self.window_start).total_seconds()

    @property
    def rate_per_second(self) -> Optional[float]:
        """Fired candidates per WALL-CLOCK second, or ``None`` below one whole observation.

        ⚠️ NOT exposure-normalized (quant S1-3): the numerator is regime-conditional while the
        wall-clock denominator is not, so λ̂ understates by the inverse regime occupancy and a
        z-score built on it OVER-ignites. S8 must consume :attr:`rate_per_observation` (unit-closed)
        unless it explicitly corrects for occupancy. The gate is >= 1.0 whole observation (quant
        S2-4): a straddling run's crumb (e.g. 0.03 of one observation) is not a sample, and a 0.0
        rate reported off it would be confidence the window never earned.
        """
        if self.observation_count < 1.0:
            return None
        return self.candidate_count / self.window_seconds

    @property
    def rate_per_observation(self) -> Optional[float]:
        """Fired candidates per CELL-OBSERVATION — the exposure-normalized λ̂ form (quant S1-3).

        Immune to regime occupancy, downtime and weapon-count drift by construction: both numerator
        and denominator live on the same (frame x reporting-weapon) axis. ``None`` below one whole
        observation (same fail-safe as above — 표본 없으면 abstain, §5.3).
        """
        if self.observation_count < 1.0:
            return None
        return self.candidate_count / self.observation_count

    @property
    def peer_rate_per_second(self) -> Optional[float]:
        """The same rate averaged over the OTHER symbols of this regime/side (the prior), or ``None``.

        Divided by the peer SYMBOL count so it is comparable to :attr:`rate_per_second` (a per-symbol
        rate), not to their sum.
        """
        if self.peer_observation_count < 1.0 or self.peer_symbol_count == 0:
            return None
        return self.peer_candidate_count / self.window_seconds / self.peer_symbol_count

    @property
    def peer_rate_per_observation(self) -> Optional[float]:
        """Peer fired candidates per cell-observation (the exposure-normalized prior)."""
        if self.peer_observation_count < 1.0:
            return None
        return self.peer_candidate_count / self.peer_observation_count


@dataclass(frozen=True)
class ScanReasonBucket:
    """How many cell-observations of one ``(disposition, reason)`` fell inside one time bucket.

    ``observation_count`` is EFFECTIVE (window- and bucket-pro-rated), so it is fractional wherever a
    compressed run straddles a bucket edge — the same weighting, and the same stated uniformity
    assumption, as :class:`BaselineArrivalRate`. ``run_count`` is an ANY-INTERSECT cardinality: a run
    grazing the bucket counts once, so it measures how many distinct runs touched the bucket, never
    how many observations they contributed.
    """

    bucket_start: datetime
    bucket_end: datetime
    disposition: ScanDisposition
    reason: str
    observation_count: float
    run_count: int

    def __post_init__(self) -> None:
        _aware(self.bucket_start, "bucket_start")
        _aware(self.bucket_end, "bucket_end")
        if self.bucket_end <= self.bucket_start:
            raise ValueError("bucket_end must be after bucket_start")
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        if not isinstance(self.disposition, ScanDisposition):
            raise ValueError("disposition must be a ScanDisposition")
        if (
            not math.isfinite(self.observation_count)
            or self.observation_count < 0
        ):
            raise ValueError("observation_count must be a finite non-negative number")
        if isinstance(self.run_count, bool) or not isinstance(self.run_count, int) or self.run_count < 1:
            raise ValueError("run_count must be a positive int")


@dataclass(frozen=True)
class ScanDispositionWriteResult:
    """What one frame's batch did to the plane — the completeness primitives.

    ``expected`` is the PRODUCER's expectation (active weapons x sides), NOT the batch length: a
    batch-derived expectation is a tautology that can never detect a missing cell (quant S1). So
    ``missing = expected - opened - extended - duplicate - conflict`` counts cells the producer owed
    the plane and never handed over — the MNAR signal a fail-soft sink otherwise hides.
    """

    expected: int
    opened: int
    extended: int
    duplicate: int
    conflict: int

    def __post_init__(self) -> None:
        for name in ("expected", "opened", "extended", "duplicate", "conflict"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if self.accounted > self.expected:
            raise ValueError("write result accounted for more cells than expected")

    @property
    def accounted(self) -> int:
        return self.opened + self.extended + self.duplicate + self.conflict

    @property
    def written(self) -> int:
        """Cells that produced a NEW durable observation (a replay is not a write)."""
        return self.opened + self.extended

    @property
    def missing(self) -> int:
        return self.expected - self.accounted


_RUN_COLUMNS = """
    seq, symbol, strategy_id, side, style, regime, disposition, reason, reasons_json,
    opinion_fired, first_frame_id, first_event_time, first_observed_at, first_available_at,
    last_frame_id, last_event_time, last_observed_at, last_available_at, observation_count,
    config_digest, code_digest, arsenal_digest, capture_session_id, first_opinion_id,
    first_scenario_id, first_input_digest, first_detection_count, first_group_scores_json,
    first_detail_json, near_miss_json, near_miss_margin_json
"""


class SqliteScanDispositionStore:
    """Durable (WAL) append-only scan-denominator plane: run-compressed writes + span reads."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        max_observation_gap_seconds: float = DEFAULT_MAX_OBSERVATION_GAP_SECONDS,
    ) -> None:
        gap = float(max_observation_gap_seconds)
        if not math.isfinite(gap) or gap <= 0:
            raise ValueError("max_observation_gap_seconds must be a finite positive duration")
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._max_gap = gap
        self._pool = SqliteConnectionPool(
            self._path, timeout=self._connect_timeout, name="scan_disposition"
        )
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this store opened (teardown; safe to repeat)."""

        self._pool.close()

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS scan_dispositions (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    disposition TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    reasons_json TEXT NOT NULL,
                    opinion_fired INTEGER NOT NULL,
                    first_frame_id TEXT NOT NULL,
                    first_event_time REAL NOT NULL,
                    first_observed_at REAL NOT NULL,
                    first_available_at REAL NOT NULL,
                    last_frame_id TEXT NOT NULL,
                    last_event_time REAL NOT NULL,
                    last_observed_at REAL NOT NULL,
                    last_available_at REAL NOT NULL,
                    observation_count INTEGER NOT NULL,
                    config_digest TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    arsenal_digest TEXT NOT NULL,
                    capture_session_id TEXT NOT NULL,
                    first_opinion_id TEXT,
                    first_scenario_id TEXT,
                    first_input_digest TEXT,
                    first_detection_count INTEGER NOT NULL,
                    first_group_scores_json TEXT,
                    first_detail_json TEXT,
                    -- Replay identity is (cell, frame, capture session). The session belongs in the
                    -- key because it is part of run identity: a frame_id is a hash of the frame's
                    -- INPUTS, so a restart on unchanged data re-derives the same frame_id, and
                    -- without the session that legitimate second deployment's observation would be
                    -- rejected as a divergent replay (a false capture-loss alarm).
                    UNIQUE (symbol, strategy_id, side, first_frame_id, capture_session_id)
                );
                CREATE INDEX IF NOT EXISTS idx_scan_dispositions_cell
                    ON scan_dispositions (symbol, strategy_id, side, seq);
                CREATE INDEX IF NOT EXISTS idx_scan_dispositions_span
                    ON scan_dispositions (first_event_time, last_event_time);
                CREATE INDEX IF NOT EXISTS idx_scan_dispositions_observed
                    ON scan_dispositions (symbol, side, regime, last_observed_at);
                -- D2(2026-09-14): 데스크의 일일 funnel 은 셀별 최신 상태를
                -- (``crypto_reader._daily_funnel_from_store``) ``GROUP BY symbol, strategy_id,
                -- side`` 로 뽑는다. 위 ``_cell`` 인덱스는 GROUP BY 순서만 주고 값 4개를 테이블에서
                -- 다시 읽어야 해서 90,493행 × 테이블 조회였다 — 실측(라이브 사본) 0.297 s, 봇과
                -- 디스크를 다투는 LOW I/O 데스크에서는 ``/api/observe`` 의 structure_conflict
                -- 단계가 9.89 s 였다. 읽는 열을 전부 실어 index-only 로 만든다: 같은 결과
                -- (동일성 검증 완료), 0.031 s, 파일 +8 MB. 쓰기 계약·행·키는 그대로다.
                CREATE INDEX IF NOT EXISTS idx_scan_dispositions_cell_cover
                    ON scan_dispositions (symbol, strategy_id, side, seq,
                                          last_event_time, first_event_time, disposition, reason);
                """
            )
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(scan_dispositions)")
            }
            if "near_miss_json" not in columns:
                # 2026-09-06 near-miss census: a pure DDL append. Existing rows stay NULL, which
                # the reader renders as an empty mapping — "not measured", not "nothing missed".
                connection.execute(
                    "ALTER TABLE scan_dispositions ADD COLUMN near_miss_json TEXT"
                )
            if "near_miss_margin_json" not in columns:
                # 2026-09-07 threshold-margin census: the same DDL append, on its OWN column so a
                # file written by the reason-only code keeps every row and reads as 미계측 here.
                connection.execute(
                    "ALTER TABLE scan_dispositions ADD COLUMN near_miss_margin_json TEXT"
                )
            install_capture_receipt_schema(connection)
        finally:
            connection.close()

    # -- write ---------------------------------------------------------------

    def record_frame(
        self,
        records: Sequence[ScanDispositionRecord],
        *,
        expected: int,
        capture_expectation: Optional[CaptureExpectation] = None,
    ) -> ScanDispositionWriteResult:
        """Persist ONE frame's cell batch in a single transaction.

        ``expected`` is the producer's own cell count for the frame (active weapons x sides) so the
        result can expose cells that never arrived. Every record must share the same
        ``(symbol, frame_id)`` and the same three clocks — a frame is one coherent instant, so a
        batch that mixes frames is a producer bug and is refused (fail-loud here; the scan lane's
        call site swallows it so a sink fault never aborts a tick).

        Per cell, in order:

        * the same capture session already opened or last extended this cell's run with this frame —
          a REPLAY. Identical payload = ``duplicate`` (no-op); divergent payload = ``conflict``
          (never silently ignored). A DIFFERENT session re-deriving the same ``frame_id`` (a restart
          on unchanged inputs) is a new observation, not a replay.
        * the frame is older than the run's last observation on either clock — ``conflict``
          (recording it would make the span run backwards).
        * compressible, same durable fact, and ADJACENT on the capture clock — the run is extended.
        * anything else opens a NEW run. Note two distinct frames may share one ``event_time``
          (the watermark is quantized by the coarsest field bucket), which is a real second
          observation, not a duplicate.
        """
        batch = tuple(records)
        if not batch:
            raise ValueError("record_frame requires at least one record")
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < len(batch):
            raise ValueError("expected must be an int no smaller than the batch")
        symbols = {record.symbol for record in batch}
        frames = {record.frame_id for record in batch}
        clocks = {(record.event_time, record.observed_at, record.available_at) for record in batch}
        if len(symbols) != 1 or len(frames) != 1 or len(clocks) != 1:
            raise ValueError("one batch must carry exactly one symbol/frame/clock set")
        cells = [record.cell for record in batch]
        if len(set(cells)) != len(cells):
            raise ValueError("a frame batch must carry each cell at most once")

        symbol = batch[0].symbol
        if capture_expectation is not None:
            if (
                capture_expectation.plane is not CapturePlane.SCAN_DISPOSITION
                or capture_expectation.source_store != Path(self._path).name
                or capture_expectation.scope_key != symbol
                or capture_expectation.expected != expected
            ):
                raise ValueError("capture expectation does not bind to this scan frame")
        opened = extended = duplicate = conflict = 0
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            open_runs = {
                (row["strategy_id"], row["side"]): row
                for row in connection.execute(
                    f"""
                    SELECT {_RUN_COLUMNS} FROM scan_dispositions
                    WHERE symbol = ? AND seq IN (
                        SELECT MAX(seq) FROM scan_dispositions WHERE symbol = ?
                        GROUP BY strategy_id, side
                    )
                    """,
                    (symbol, symbol),
                ).fetchall()
            }
            for record in batch:
                row = open_runs.get((record.strategy_id, record.side.value))
                if (
                    row is not None
                    and row["capture_session_id"] == record.capture_session_id
                    and record.frame_id
                    in (row["first_frame_id"], row["last_frame_id"])
                ):
                    # Replayed frame. Only a byte-identical fact is a no-op; a divergent payload for
                    # the same frame is a producer/consistency fault and must stay visible.
                    if _same_fact(row, record):
                        duplicate += 1
                    else:
                        conflict += 1
                    continue
                if row is not None and (
                    record.event_time.timestamp() < row["last_event_time"]
                    or record.observed_at.timestamp() < row["last_observed_at"]
                ):
                    conflict += 1
                    continue
                if (
                    row is not None
                    and record.compressible
                    and _same_fact(row, record)
                    and row["opinion_fired"] == 0
                    and (record.observed_at.timestamp() - row["last_observed_at"]) <= self._max_gap
                ):
                    connection.execute(
                        """
                        UPDATE scan_dispositions
                        SET last_frame_id = ?, last_event_time = ?, last_observed_at = ?,
                            last_available_at = ?, observation_count = observation_count + 1,
                            near_miss_json = ?, near_miss_margin_json = ?
                        WHERE seq = ?
                        """,
                        (
                            record.frame_id,
                            record.event_time.timestamp(),
                            record.observed_at.timestamp(),
                            record.available_at.timestamp(),
                            _near_miss_json(_near_miss_counts(row["near_miss_json"], record)),
                            _near_miss_margin_json(
                                _near_miss_margin_counts(row["near_miss_margin_json"], record)
                            ),
                            row["seq"],
                        ),
                    )
                    extended += 1
                    continue
                if self._insert_run(connection, record):
                    opened += 1
                else:
                    # UNIQUE (symbol, strategy_id, side, first_frame_id): this frame already opened
                    # this cell's run and a LATER run has since superseded it (so the replay guard
                    # above did not see it). Compare the stored fact before calling it a no-op.
                    stored = connection.execute(
                        f"""
                        SELECT {_RUN_COLUMNS} FROM scan_dispositions
                        WHERE symbol = ? AND strategy_id = ? AND side = ? AND first_frame_id = ?
                          AND capture_session_id = ?
                        """,
                        (
                            record.symbol,
                            record.strategy_id,
                            record.side.value,
                            record.frame_id,
                            record.capture_session_id,
                        ),
                    ).fetchone()
                    if stored is not None and _same_fact(stored, record):
                        duplicate += 1
                    else:
                        conflict += 1
            result = ScanDispositionWriteResult(
                expected=expected,
                opened=opened,
                extended=extended,
                duplicate=duplicate,
                conflict=conflict,
            )
            if capture_expectation is not None:
                source_available_at = max(record.available_at for record in batch)
                recorded_at = max(datetime.now(timezone.utc), source_available_at)
                source_digest = hashlib.sha256(
                    _canonical_json(
                        {
                            "expectation_digest": capture_expectation.expected_digest,
                            "opened": opened,
                            "extended": extended,
                            "duplicate": duplicate,
                            "conflict": conflict,
                        }
                    ).encode("utf-8")
                ).hexdigest()
                record_capture_receipt(
                    connection,
                    CaptureReceipt(
                        attempt_id=capture_expectation.attempt_id,
                        plane=CapturePlane.SCAN_DISPOSITION,
                        source_store=Path(self._path).name,
                        source_key=symbol,
                        source_digest=source_digest,
                        expectation_digest=capture_expectation.expected_digest,
                        written=result.written,
                        duplicate=result.duplicate,
                        conflict=result.conflict,
                        error=result.missing,
                        committed_at=recorded_at,
                        source_available_at=source_available_at,
                    ),
                )
            connection.execute("COMMIT")
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would
            # raise "cannot rollback - no transaction is active", masking the real cause.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        return result

    def capture_receipt(self, attempt_id: str) -> Optional[CaptureReceipt]:
        """Read this plane's authoritative transaction receipt for reconciliation."""

        return read_capture_receipt(self._path, attempt_id)

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    @staticmethod
    def _insert_run(
        connection: sqlite3.Connection, record: ScanDispositionRecord
    ) -> bool:
        """Open a new run row for ``record``; False when this frame already opened one."""
        event_time = record.event_time.timestamp()
        observed_at = record.observed_at.timestamp()
        available_at = record.available_at.timestamp()
        return (
            connection.execute(
                """
                INSERT OR IGNORE INTO scan_dispositions (
                    symbol, strategy_id, side, style, regime, disposition, reason, reasons_json,
                    opinion_fired, first_frame_id, first_event_time, first_observed_at,
                    first_available_at, last_frame_id, last_event_time, last_observed_at,
                    last_available_at, observation_count, config_digest, code_digest,
                    arsenal_digest, capture_session_id, first_opinion_id, first_scenario_id,
                    first_input_digest, first_detection_count, first_group_scores_json,
                    first_detail_json, near_miss_json, near_miss_margin_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1,
                          ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.symbol,
                    record.strategy_id,
                    record.side.value,
                    record.style,
                    record.regime,
                    record.disposition.value,
                    record.reason,
                    record.reasons_json,
                    1 if record.opinion_fired else 0,
                    record.frame_id,
                    event_time,
                    observed_at,
                    available_at,
                    record.frame_id,
                    event_time,
                    observed_at,
                    available_at,
                    record.config_digest,
                    record.code_digest,
                    record.arsenal_digest,
                    record.capture_session_id,
                    record.opinion_id,
                    record.scenario_id,
                    record.input_digest,
                    record.detection_count,
                    _canonical_json(dict(record.group_scores)) if record.group_scores else None,
                    _canonical_json(dict(record.detail)) if record.detail else None,
                    _near_miss_json(_near_miss_counts(None, record)),
                    _near_miss_margin_json(_near_miss_margin_counts(None, record)),
                ),
            ).rowcount
            > 0
        )

    # -- read ----------------------------------------------------------------

    def runs(
        self,
        *,
        symbol: Optional[str] = None,
        strategy_id: Optional[str] = None,
        side: Optional[Side] = None,
    ) -> List[ScanDispositionRun]:
        """Every recorded run matching the filters, ascending by insertion order."""
        clauses = []
        parameters: List[object] = []
        if symbol is not None:
            clauses.append("symbol = ?")
            parameters.append(symbol.strip().upper())
        if strategy_id is not None:
            clauses.append("strategy_id = ?")
            parameters.append(strategy_id.strip())
        if side is not None:
            clauses.append("side = ?")
            parameters.append(side.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        connection = self._connect()
        try:
            rows = connection.execute(
                f"SELECT {_RUN_COLUMNS} FROM scan_dispositions {where} ORDER BY seq ASC",
                tuple(parameters),
            ).fetchall()
        finally:
            connection.close()
        return [_row_to_run(row) for row in rows]

    def dispositions_at(
        self, event_time: datetime
    ) -> Mapping[Tuple[str, str, str], ScanDispositionAsOf]:
        """Every cell's disposition AT one frame instant — the denominator, reconstructed.

        This is what makes run compression lossless: a frame is covered by a run whose span contains
        its ``event_time``, so the cell map of any past frame is recoverable even though most of its
        cells cost no row of their own. Returns the NARROWED
        :class:`ScanDispositionAsOf` — never the run row, whose ``last_*`` / ``observation_count``
        describe frames after ``event_time``.

        When two frames share one watermark (possible — the watermark is quantized by the coarsest
        field bucket), the LAST run recorded at that instant wins, i.e. the most recent knowledge as
        of ``event_time``. Frame-level resolution is available through :meth:`runs` and
        ``first_frame_id`` / ``last_frame_id``.

        ⚠️ EVENT-TIME reconstruction ONLY — NOT a knowledge-time (PIT ``available_at``) read
        (codex T5, 2026-08-04): the span filter below ignores when each observation became
        AVAILABLE, so a row whose fact arrived later still appears at its event instant. Fine
        for offline denominators/diagnostics; NEVER feed this into a live decision or a
        backtest feature join — a knowledge-time consumer needs a new reader that bounds
        ``available_at`` (and run compression discards per-observation availability, so that
        reader would need finer rows).
        """
        instant = _epoch(event_time, "event_time")
        connection = self._connect()
        try:
            rows = connection.execute(
                f"""
                SELECT {_RUN_COLUMNS} FROM scan_dispositions
                WHERE first_event_time <= ? AND last_event_time >= ?
                ORDER BY seq ASC
                """,
                (instant, instant),
            ).fetchall()
        finally:
            connection.close()
        covering = [_row_to_as_of(row) for row in rows]
        return MappingProxyType({entry.cell: entry for entry in covering})

    def baseline_arrival_rate(
        self,
        *,
        symbol: str,
        side: Side,
        regime: str,
        window_start: datetime,
        window_end: datetime,
        include_peers: bool = True,
    ) -> BaselineArrivalRate:
        """The λ̂ denominator for one ``(symbol, regime, side)`` over a window (S7 §5.3 — pure read).

        🔴 WINDOW-INTERSECTION weighting (S8 선행 봉합 — quant REFUTE S1, 2패스). The first cut
        attributed a run by its OPENING frame and summed its WHOLE-LIFETIME ``observation_count``,
        which broke the DENOMINATOR in both directions (the numerator was always exact — a FIRED
        cell is never run-compressed, so 후보 행은 구식 귀속에서도 정확했다; §3-N 정정): a run
        opened BEFORE the window that spans it contributed ZERO (quiet-window false "no sample"),
        and a run opened INSIDE contributed observations from AFTER ``window_end``. Now every run
        whose span intersects the window contributes ``observation_count × |span ∩ window| /
        |span|``, measured on the OBSERVED_AT axis — the ONE axis whose uniformity is an actual
        invariant (``max_observation_gap_seconds`` bounds consecutive observations there; the event
        axis carries no such bound and collapses to a point for same-watermark runs). The estimate
        is exact for single-observation rows and the only honest estimator for compressed runs,
        whose per-observation times the compression deliberately discards (stated assumption).

        S8 소비 계약 3줄 (grok REFUTE — the residual skews a consumer must know, not silent):
        (a) the uniform estimate UNDERCOUNTS discrete frames near window edges (2.5 vs 3 on a 30s
        grid) — conservative for an n/SE use (over-suppression direction, never over-ignition);
        (b) the window axis is CAPTURE (observed_at) time — a caller passing
        ``window_end <= ManageFrame.observed_at`` counts no observation captured past that instant
        (quant S1-2: the earlier event-time wording pointed at a field the frame does not carry and
        let capture-lagged frames through). A HISTORICAL read of a run that later grew still sees
        the completed span's density (live n >= historical n — conservative for an n use);
        knowledge-time (``available_at``) PIT for backfills is deliberately NOT this API — S8 must
        add an explicit policy if it replays;
        (c) ``strategy_count``/``peer_symbol_count`` are ANY-INTERSECT cardinalities (unweighted
        COUNT DISTINCT) — an edge-grazing run counts fully toward diversity.

        Aggregated in SQLite over ``idx_scan_dispositions_observed`` (the observed_at-axis index —
        ``idx_scan_dispositions_span`` indexes the EVENT axis this query no longer filters on; 검수
        S2 정정). The peer aggregate is the same query with ``symbol <> ?`` — an unavoidable
        near-full scan — so both sides of a shrinkage estimate come from ONE definition; a caller
        that reads only the OWN cell (S8's per-tick expectation) passes ``include_peers=False`` and
        skips that scan entirely (peer fields come back 0 / ``peer_rate_per_observation`` None).
        Read-only — this plane is feeding a decision input since S8, but never writes.
        """
        symbol = _text(symbol, "symbol").upper()
        regime = _text(regime, "regime")
        if not isinstance(side, Side):
            raise ValueError("side must be a Side")
        start = _epoch(window_start, "window_start")
        end = _epoch(window_end, "window_end")
        if end <= start:
            raise ValueError("window_end must be after window_start")
        # weight = observation_count x |span ∩ window| / |span|, measured on the OBSERVED_AT axis
        # (quant S1-1): the uniformity this estimate assumes is actually GUARANTEED there — the run
        # extends only while consecutive observations are <= max_observation_gap_seconds apart on
        # observed_at — while the event axis carries no such invariant (a same-watermark multi-frame
        # run has first_event == last_event and would full-weight at a point). The degenerate branch
        # is therefore keyed on the COUNT (a genuine single observation), not on span collapse.
        weight_sql = """
            CASE WHEN observation_count <= 1
                      OR last_observed_at <= first_observed_at
                 THEN observation_count * 1.0
                 ELSE observation_count
                      * (MIN(last_observed_at, ?) - MAX(first_observed_at, ?))
                      / (last_observed_at - first_observed_at)
            END
        """
        query = f"""
            SELECT
                COALESCE(SUM(CASE WHEN disposition = ? THEN ({weight_sql}) ELSE 0 END), 0)
                    AS candidates,
                COALESCE(SUM({weight_sql}), 0) AS observations,
                COUNT(DISTINCT strategy_id) AS strategies,
                COUNT(DISTINCT symbol) AS symbols
            FROM scan_dispositions
            WHERE side = ? AND regime = ?
              AND last_observed_at >= ? AND first_observed_at <= ?
              AND symbol {{comparison}} ?
        """
        # textual placeholder order: candidates(disposition, weight end/start) ->
        # observations(weight end/start) -> side, regime, span-intersect(start, end), symbol
        parameters = (
            ScanDisposition.CANDIDATE.value,
            end,
            start,
            end,
            start,
            side.value,
            regime,
            start,
            end,
            symbol,
        )
        connection = self._connect()
        try:
            own = connection.execute(
                query.format(comparison="="), parameters
            ).fetchone()
            peer = (
                connection.execute(query.format(comparison="<>"), parameters).fetchone()
                if include_peers
                else None
            )
        finally:
            connection.close()
        return BaselineArrivalRate(
            symbol=symbol,
            side=side,
            regime=regime,
            window_start=window_start,
            window_end=window_end,
            candidate_count=float(own["candidates"]),
            observation_count=float(own["observations"]),
            strategy_count=int(own["strategies"]),
            peer_candidate_count=0.0 if peer is None else float(peer["candidates"]),
            peer_observation_count=0.0 if peer is None else float(peer["observations"]),
            peer_symbol_count=0 if peer is None else int(peer["symbols"]),
        )

    def reason_hours(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        bucket_origin: datetime,
        bucket_seconds: float = 3600.0,
        symbol: Optional[str] = None,
    ) -> Tuple[ScanReasonBucket, ...]:
        """Cell-observations per ``(time bucket, disposition, reason)`` — the time-of-day view.

        Run compression stores a stable cell as ONE row spanning hours (live 2026-09-03: one row
        carried ``observation_count = 810``), so a consumer counting rows sees one observation where
        the denominator holds hundreds, and cannot ask "which hours did this abstention actually
        cover?" at all. The frames are still there: run extension is bounded by
        ``max_observation_gap_seconds``, which makes a run's observations uniform on the CAPTURE axis
        to within one tick, so splitting a run across buckets is exact to that tick — the same
        window-intersection weighting :meth:`baseline_arrival_rate` already applies, now also cut at
        bucket edges. **No new writer and no new table**: this is a pure read of the rows the plane
        already holds, so the time axis costs nothing on disk and cannot drift from the denominator.

        ``bucket_origin`` + ``bucket_seconds`` define the grid, which is how a caller asks for LOCAL
        hours without this module guessing a timezone: pass any KST hour boundary as the origin and
        the buckets land on KST hours. Returned instants stay UTC (this plane's one convention).

        Contract, inherited verbatim from :meth:`baseline_arrival_rate` and restated rather than
        assumed: the axis is CAPTURE time (``observed_at``), not knowledge time — a backfill-aware
        (PIT ``available_at``) read is deliberately NOT this API; the uniform split UNDERCOUNTS
        discrete frames at bucket edges (2.5 vs 3 on a 30s grid); and a run still growing shows only
        the span it has reached. Offline forensics and denominator audits only — nothing on a
        decision path reads this.
        """
        start = _epoch(window_start, "window_start")
        end = _epoch(window_end, "window_end")
        if end <= start:
            raise ValueError("window_end must be after window_start")
        origin = _epoch(bucket_origin, "bucket_origin")
        width = float(bucket_seconds)
        if not math.isfinite(width) or width <= 0:
            raise ValueError("bucket_seconds must be a finite positive duration")
        parameters: List[object] = [start, end]
        symbol_clause = ""
        if symbol is not None:
            symbol_clause = " AND symbol = ?"
            parameters.append(_text(symbol, "symbol").upper())
        connection = self._connect()
        try:
            rows = connection.execute(
                f"""
                SELECT disposition, reason, first_observed_at, last_observed_at, observation_count
                FROM scan_dispositions
                WHERE last_observed_at >= ? AND first_observed_at <= ?{symbol_clause}
                """,
                tuple(parameters),
            ).fetchall()
        finally:
            connection.close()

        weights: dict = {}
        runs: dict = {}
        for row in rows:
            span_start = float(row["first_observed_at"])
            span_end = float(row["last_observed_at"])
            count = int(row["observation_count"])
            key_head = (ScanDisposition(row["disposition"]), row["reason"])
            covered_start = max(span_start, start)
            covered_end = min(span_end, end)
            if count <= 1 or span_end <= span_start:
                # A genuine single observation (or a run whose span collapsed): it belongs whole to
                # the bucket holding its own instant — splitting a point would invent a spread.
                if not start <= span_start <= end:
                    continue
                index = math.floor((span_start - origin) / width)
                key = (index, *key_head)
                weights[key] = weights.get(key, 0.0) + float(count)
                runs[key] = runs.get(key, 0) + 1
                continue
            density = count / (span_end - span_start)
            first_index = math.floor((covered_start - origin) / width)
            last_index = math.floor((covered_end - origin) / width)
            for index in range(first_index, last_index + 1):
                bucket_start = origin + index * width
                overlap = min(covered_end, bucket_start + width) - max(
                    covered_start, bucket_start
                )
                if overlap <= 0:
                    continue
                key = (index, *key_head)
                weights[key] = weights.get(key, 0.0) + overlap * density
                runs[key] = runs.get(key, 0) + 1

        return tuple(
            ScanReasonBucket(
                bucket_start=_instant(origin + index * width),
                bucket_end=_instant(origin + (index + 1) * width),
                disposition=disposition,
                reason=reason,
                observation_count=weight,
                run_count=runs[(index, disposition, reason)],
            )
            for (index, disposition, reason), weight in sorted(
                weights.items(), key=lambda item: (item[0][0], item[0][1].value, item[0][2])
            )
        )

    def observation_count(self) -> int:
        """Total cell-observations covered by the plane (runs weighted by their frame count).

        A full-table aggregate: an audit read, never a hot path.
        """
        connection = self._connect()
        try:
            total = connection.execute(
                "SELECT COALESCE(SUM(observation_count), 0) FROM scan_dispositions"
            ).fetchone()[0]
        finally:
            connection.close()
        return int(total)


#: Distinct reasons kept per detector in one run; the rest fold into ``_other`` so a detector
#: that (wrongly) emits a value-bearing reason cannot grow a row without bound.
NEAR_MISS_REASONS_PER_DETECTOR = 16
NEAR_MISS_OTHER_REASON = "_other"


def _near_miss_mapping(encoded: Optional[str]) -> Mapping[str, Mapping[str, int]]:
    """Decode a run's ``near_miss_json`` (``None`` = legacy row = 미계측 -> empty mapping)."""
    if not encoded:
        return MappingProxyType({})
    decoded = json.loads(encoded)
    return MappingProxyType(
        {
            str(detector): MappingProxyType({str(k): int(v) for k, v in reasons.items()})
            for detector, reasons in decoded.items()
        }
    )


def _near_miss_counts(
    existing: Optional[str], record: ScanDispositionRecord
) -> dict[str, dict[str, int]]:
    """``existing`` counts + this frame's reasons (one frame adds exactly 1 per detector)."""
    counts: dict[str, dict[str, int]] = (
        {} if not existing else {d: dict(r) for d, r in json.loads(existing).items()}
    )
    for detector_id, reason in record.near_miss.items():
        reasons = counts.setdefault(str(detector_id), {})
        key = str(reason)
        if key not in reasons and len(reasons) >= NEAR_MISS_REASONS_PER_DETECTOR:
            key = NEAR_MISS_OTHER_REASON
        reasons[key] = reasons.get(key, 0) + 1
    return counts


def _near_miss_json(counts: Mapping[str, Mapping[str, int]]) -> Optional[str]:
    return _canonical_json({d: dict(r) for d, r in counts.items()}) if counts else None


#: The FIXED margin bins (2026-09-07). Fixed because they are a census key: a run's counters are
#: merged across restarts and code versions, so a boundary that moved would silently mix two
#: populations. Lower-inclusive, upper-exclusive — except the last named bin, which is CLOSED at
#: 1.00: ``>1.00`` names a strict inequality and it is the contract-violation signal (the ratio says
#: the frame passed yet the guard fired — an inverted or mis-paired margin), while a margin of
#: exactly 1.00 is a guard sitting ON its dial (a ``<=`` comparison at its edge), which is a
#: legitimate near miss and belongs with the 5%-relaxation bucket.
NEAR_MISS_MARGIN_BINS = ("<0.50", "0.50-0.80", "0.80-0.95", "0.95-1.00", ">1.00")


def _margin_bin(margin: float) -> str:
    """The fixed bin a distance-from-dial ratio falls in (1.0 = the guard's edge)."""
    if margin > 1.0:
        return NEAR_MISS_MARGIN_BINS[4]
    if margin >= 0.95:
        return NEAR_MISS_MARGIN_BINS[3]
    if margin >= 0.80:
        return NEAR_MISS_MARGIN_BINS[2]
    if margin >= 0.50:
        return NEAR_MISS_MARGIN_BINS[1]
    return NEAR_MISS_MARGIN_BINS[0]


def _near_miss_margin_mapping(
    encoded: str | None,
) -> Mapping[str, Mapping[str, Mapping[str, int]]]:
    """Decode a run's ``near_miss_margin_json`` (``None`` = not measured -> empty mapping)."""
    if not encoded:
        return MappingProxyType({})
    decoded = json.loads(encoded)
    return MappingProxyType(
        {
            str(detector): MappingProxyType(
                {
                    str(reason): MappingProxyType(
                        {str(label): int(frames) for label, frames in bins.items()}
                    )
                    for reason, bins in reasons.items()
                }
            )
            for detector, reasons in decoded.items()
        }
    )


def _near_miss_margin_counts(
    existing: str | None, record: ScanDispositionRecord
) -> dict[str, dict[str, dict[str, int]]]:
    """``existing`` bin counters + this frame's margins (one frame adds 1 to ONE bin per detector).

    The reason level is the frame's own ``near_miss`` code for that detector and carries the same
    per-detector cap as :func:`_near_miss_counts`, so a detector emitting value-bearing reasons
    cannot grow the row without bound here either.
    """
    counts: dict[str, dict[str, dict[str, int]]] = (
        {}
        if not existing
        else {
            detector: {reason: dict(bins) for reason, bins in reasons.items()}
            for detector, reasons in json.loads(existing).items()
        }
    )
    for detector_id, margin in record.near_miss_margin.items():
        reasons = counts.setdefault(str(detector_id), {})
        key = str(record.near_miss[detector_id])
        if key not in reasons and len(reasons) >= NEAR_MISS_REASONS_PER_DETECTOR:
            key = NEAR_MISS_OTHER_REASON
        bins = reasons.setdefault(key, {})
        label = _margin_bin(float(margin))
        bins[label] = bins.get(label, 0) + 1
    return counts


def _near_miss_margin_json(
    counts: Mapping[str, Mapping[str, Mapping[str, int]]]
) -> str | None:
    return (
        _canonical_json(
            {d: {r: dict(b) for r, b in reasons.items()} for d, reasons in counts.items()}
        )
        if counts
        else None
    )


def _same_fact(row: sqlite3.Row, record: ScanDispositionRecord) -> bool:
    """Whether ``record`` states the SAME durable fact as an existing run row.

    Identity includes the learning-cell axes (``regime``, ``style``) and the deployment identity
    (config / code / arsenal digest + capture session): a regime flip, a dial change, a weapon-spec
    change or a restart must all start a NEW run, otherwise one run would span two different cells
    or two different arsenals and the per-cell denominator would be wrong.
    """
    return (
        row["disposition"] == record.disposition.value
        and row["reasons_json"] == record.reasons_json
        and row["regime"] == record.regime
        and row["style"] == record.style
        and row["opinion_fired"] == (1 if record.opinion_fired else 0)
        and row["config_digest"] == record.config_digest
        and row["code_digest"] == record.code_digest
        and row["arsenal_digest"] == record.arsenal_digest
        and row["capture_session_id"] == record.capture_session_id
    )


def _evidence(row: sqlite3.Row) -> dict:
    return {
        "seq": int(row["seq"]),
        "symbol": row["symbol"],
        "strategy_id": row["strategy_id"],
        "side": Side(row["side"]),
        "style": row["style"],
        "regime": row["regime"],
        "disposition": ScanDisposition(row["disposition"]),
        "reason": row["reason"],
        "reasons": tuple(json.loads(row["reasons_json"])),
        "opinion_fired": bool(row["opinion_fired"]),
        "first_frame_id": row["first_frame_id"],
        "first_event_time": _instant(row["first_event_time"]),
        "first_observed_at": _instant(row["first_observed_at"]),
        "first_available_at": _instant(row["first_available_at"]),
        "config_digest": row["config_digest"],
        "code_digest": row["code_digest"],
        "arsenal_digest": row["arsenal_digest"],
        "capture_session_id": row["capture_session_id"],
        "first_opinion_id": row["first_opinion_id"],
        "first_scenario_id": row["first_scenario_id"],
        "first_input_digest": row["first_input_digest"],
        "first_detection_count": int(row["first_detection_count"]),
        "first_group_scores": MappingProxyType(
            {}
            if row["first_group_scores_json"] is None
            else json.loads(row["first_group_scores_json"])
        ),
        "first_detail": MappingProxyType(
            {} if row["first_detail_json"] is None else json.loads(row["first_detail_json"])
        ),
        "near_miss": _near_miss_mapping(row["near_miss_json"]),
        "near_miss_margin": _near_miss_margin_mapping(row["near_miss_margin_json"]),
    }


def _row_to_as_of(row: sqlite3.Row) -> ScanDispositionAsOf:
    return ScanDispositionAsOf(**_evidence(row))


def _row_to_run(row: sqlite3.Row) -> ScanDispositionRun:
    return ScanDispositionRun(
        last_frame_id=row["last_frame_id"],
        last_event_time=_instant(row["last_event_time"]),
        last_observed_at=_instant(row["last_observed_at"]),
        last_available_at=_instant(row["last_available_at"]),
        observation_count=int(row["observation_count"]),
        **_evidence(row),
    )


__all__ = [
    "BaselineArrivalRate",
    "CLASSIFIER_CODE_DIGEST",
    "DATA_UNUSABLE_REASON_PREFIXES",
    "DEFAULT_MAX_OBSERVATION_GAP_SECONDS",
    "EVALUATION_ERROR_REASON_PREFIXES",
    "FRAME_ERROR_REASON_PREFIX",
    "OPINION_NOT_PRODUCED_REASON",
    "STRUCTURAL_REJECT_REASONS",
    "ScanDisposition",
    "ScanDispositionAsOf",
    "ScanDispositionRecord",
    "ScanDispositionRun",
    "ScanDispositionWriteResult",
    "ScanReasonBucket",
    "SqliteScanDispositionStore",
    "WEAPON_ERROR_REASON_PREFIX",
    "arsenal_digest",
    "classify_reasons",
    "scan_capture_expectation_digest",
    "disposition_for_materialization",
    "new_capture_session_id",
]
