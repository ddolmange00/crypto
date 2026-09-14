"""Durable point-in-time CellKey calibration and edge production."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Mapping, Optional, Protocol, Sequence

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    install_capture_receipt_schema,
    record_capture_receipt,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    CaptureExpectation,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.research.learn.attribution import quantity_reconciles
from auto_trade.research.learn.effective_n import EffectiveObservation, effective_sample_size
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.strategies.models import Side


logger = logging.getLogger(__name__)


def _row_availability(row: sqlite3.Row) -> str:
    """관측의 지식 시각 — ``available_at``(신규 fold 스탬프) 없으면 ``observed_at``(레거시).

    PIT 가용시계(codex S0, 2026-08-05): observed_at 은 이벤트 시각이라 gap back-fill 소급
    스탬프를 그대로 물려받는다 — "언제 알려졌는가"는 이 함수가 소유한다."""
    try:
        value = row["available_at"]
    except (KeyError, IndexError):
        value = None
    return value if value is not None else row["observed_at"]


def _row_optional(row: sqlite3.Row, name: str):
    """A column's value, or ``None`` when this row's schema predates the column."""
    try:
        return row[name]
    except (KeyError, IndexError):
        return None


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _timestamp(value: datetime) -> str:
    _aware(value, "timestamp")
    return value.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class CalibrationOutcomeRefV1:
    """Identity-only PIT reference from a position outcome to its source fills."""

    position_id: str
    source_event_ids: tuple[str, ...]
    available_at: datetime
    source_economics_refs: tuple[tuple[str, str, bool], ...] = ()
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not str(self.position_id).strip():
            raise ValueError("position_id must be non-empty")
        _aware(self.available_at, "available_at")
        event_ids = tuple(str(value).strip() for value in self.source_event_ids)
        if not event_ids or any(not value for value in event_ids):
            raise ValueError("source_event_ids must contain non-empty ids")
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("source_event_ids must be unique")
        object.__setattr__(self, "source_event_ids", event_ids)
        economics_refs = tuple(
            (str(event_id).strip(), str(digest).strip(), bool(complete))
            for event_id, digest, complete in self.source_economics_refs
        )
        if any(not event_id or not digest for event_id, digest, _ in economics_refs):
            raise ValueError("source_economics_refs must contain non-empty ids and digests")
        if economics_refs and tuple(item[0] for item in economics_refs) != event_ids:
            raise ValueError("source_economics_refs must exactly follow source_event_ids")
        object.__setattr__(self, "source_economics_refs", economics_refs)
        if self.schema_version != 1:
            raise ValueError("unsupported calibration outcome reference schema")

    @property
    def semantic_digest(self) -> str:
        payload = {
            "schema_version": self.schema_version,
            "position_id": self.position_id,
            "source_event_ids": list(self.source_event_ids),
            "source_economics_refs": [list(item) for item in self.source_economics_refs],
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


@dataclass(frozen=True)
class CalibrationConfig:
    """Stage-2 measurement dials, not performance claims.

    ``minimum_cell_n_eff`` is the CONTINUOUS per-cell graduation (arm) floor. It is deliberately NOT
    the campaign promotion floor — that is ``AcceptanceSpec.minimum_campaign_n_eff``
    (``learn/acceptance.py``), a one-shot judgement against an untouched holdout. The two planes are
    separate by design (졸업 = 게이트를 켠다 / 캠페인 = 게이트의 숫자를 정한다), and they used to
    share the name ``minimum_n_eff`` with a 10x gap, which read as one dial contradicting itself.

    100 is an OPERATING floor, and it is explicitly NOT the Harvey-Liu-Zhu hurdle. HLZ (RFS 2016)
    show that after decades of factor mining the honest multiple-testing hurdle is t > 3.0, i.e.
    n >= (3s/mu)^2 — at the dispersion we actually measure (s ~ 1.2R) a mu = +0.2R edge needs
    n ~ 324. 100 is where the arm gate stops being vacuous: the previous floor of 20 scored
    t ~ 0.75, so a cell could arm on pure noise, while at n = 100 the same +0.2R/1.2R edge scores
    t = 1.667, which is essentially the one-sided 95% test the LCB gate (``shrunk_lcb > 0``, z =
    1.645) already applies. In other words the floor and the LCB gate now agree on the same
    (single-test) standard instead of contradicting each other; closing the remaining gap to t > 3
    needs the band cuts redefined as significance measures (below), not a bigger n floor.

    Shrinkage does NOT add to that burden of proof, and must not be described as if it did: with
    ``prior_net_r = 0`` the credibility factor ``n/(n+k)`` is strictly positive, so
    ``shrunk_lcb = credibility * raw_lcb`` has the SAME SIGN as the raw LCB — arming is decided by
    the raw one-sided bound alone. Shrinkage only moves the magnitude, which is what the A/B/C band
    grade reads.

    ``shrinkage_k`` is not a free constant either: Buhlmann credibility fixes k = EPV / VHM =
    s^2 / tau^2 (within-cell process variance over the between-cell variance of true edges). k=150 is
    retained as the conservative lower edge of the researched 150-300 range only until the ledger has
    enough closed cells to measure it — :func:`derive_shrinkage_k` computes exactly that estimate
    offline. Nothing consumes that estimate yet; replacing k is a separate judgement once the sample
    exists.

    The A/B/C band cuts (+0.20/+0.10/0.00 net-R) remain PROVISIONAL absolute-R dials with no research
    authority. The literature-correct form is a significance measure (PSR/DSR) rather than an
    absolute return, carrying a multiple-comparison correction across the cell grid (for N cells the
    hurdle scales like t* ~ sqrt(2 ln N)). That redefinition is deferred, not done here.

    LIVE EFFECT OF THESE DIALS (졸업 루프 완결 2026-08-05): these gates now bite in THREE live
    places — ①the record-only proposal lane (``evaluate_graduation_candidates`` → proposals
    store → 데스크 승인 큐), ②the approval apply path (데스크 승인 버튼 →
    ``record_monotonicity_verification`` → transition when still eligible), ③the armed-cell
    proof maintenance inside every fold (``_maintain_armed_proof`` — keeps an approved arm
    current, auto-demotes on gate failure). Promotion is ALWAYS 대표님-approval-gated; only
    maintenance/demotion are automatic.
    """

    prior_net_r: float = 0.0
    shrinkage_k: float = 150.0
    minimum_cell_n_eff: float = 100.0
    band_a_min: float = 0.20
    band_b_min: float = 0.10
    band_c_min: float = 0.0
    model_version: str = "cell-calibration-v3:k150:n100:a020:b010:c000"

    def __post_init__(self) -> None:
        for name in (
            "prior_net_r",
            "shrinkage_k",
            "minimum_cell_n_eff",
            "band_a_min",
            "band_b_min",
            "band_c_min",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} must be numeric")
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            object.__setattr__(self, name, value)
        if self.shrinkage_k <= 0 or self.minimum_cell_n_eff <= 0:
            raise ValueError("shrinkage_k and minimum_cell_n_eff must be positive")
        if not self.band_a_min > self.band_b_min > self.band_c_min:
            raise ValueError("calibration band cuts must satisfy A > B > C")
        version = self.model_version.strip()
        if not version:
            raise ValueError("model_version must be non-empty")
        object.__setattr__(self, "model_version", version)


@dataclass(frozen=True)
class ShrinkageEstimate:
    """Measured Buhlmann credibility components behind ``CalibrationConfig.shrinkage_k``."""

    epv: float
    vhm: float
    shrinkage_k: float
    cell_count: int
    observation_count: int


def derive_shrinkage_k(
    cell_samples: Mapping[object, Sequence[float]],
) -> ShrinkageEstimate | None:
    """Estimate k = EPV / VHM = s^2 / tau^2 from per-cell samples of ONE quantity.

    The estimator is quantity-agnostic: k is the credibility of WHATEVER per-cell quantity the caller
    passes, and it must be applied only to a coefficient of that same quantity (Bühlmann's EPV/VHM
    are variance components of the measured variable). The calibration plane passes realised
    net-R; the excursion plane (``learn/excursion_stats``) passes each cell's κ-normalized
    ``peak_giveback_norm_r`` so the give-back coefficient carries a k measured on give-back itself
    (2026-09-06 — the earlier net-R proxy for that consumer is gone).

    ``shrinkage_k`` is not a taste parameter. Buhlmann credibility fixes the weight
    ``n / (n + k)`` with k = (expected within-cell process variance) / (variance of the cells' TRUE
    means). Both are measurable from the observation ledger, so this replaces "k=150 is the
    conservative end of a researched range" with an arithmetic identity once enough cells have
    closed samples: at s = 1.2R and tau = 0.098R it returns k ~ 150, which is why the current
    default is not being changed on the spot.

    ``cell_net_r`` maps a cell (any hashable label — ``CellKey`` in practice) to that cell's realised
    net-R values. EPV is the pooled within-cell sample variance. VHM is the Buhlmann-Straub unbiased
    estimator ``[ SUM n_i (m_i - m_w)^2 - (r - 1) EPV ] / [ N - SUM n_i^2 / N ]`` with the
    exposure-weighted grand mean ``m_w``: each cell mean carries noise ``EPV / n_i``, so the spread of
    a few short cells is mostly sampling error and must be subtracted, not credited. Cell counts are
    deeply unequal in practice, which is exactly where the naive corrections break — an equally
    weighted spread minus ``EPV / mean(n_i)`` UNDER-subtracts noise (by Jensen, ``mean(1/n_i) >=
    1 / mean(n_i)``) and reports a confident k where there is no measurable signal: at
    ``n = (2, 2, 100)`` with unit within-cell variance and cell means separated only by sampling
    noise, that form returns k = 16.4 while this estimator correctly abstains.

    Returns ``None`` — never a fabricated number — when the estimate is not measurable: fewer than
    two cells carry >= 2 observations, or the corrected VHM is non-positive (the cells are
    indistinguishable at this sample size, i.e. k is effectively unbounded).

    KNOWN BIAS (audit 2026-09-05): EPV/VHM here are computed from RAW per-cell sample counts
    (``len(sample)``), not from the autocorrelation- and concurrency-adjusted ``n_eff`` the fold
    actually credits (``learn/effective_n.effective_sample_size``). When outcomes inside a cell are
    positively autocorrelated the raw count OVERSTATES the information in that cell, which inflates
    the Buhlmann-Straub noise correction subtracted from VHM less than it should — the estimate comes
    out with a VHM that is too large and therefore a k that is too SMALL, i.e. it credits a short
    cell more than the dependence structure warrants. Correcting it requires the per-cell ``n_eff``
    to be passed in alongside the samples (this function only receives the values), so it is a
    follow-up, not something this signature can do. Until then read a low k from here as a lower
    bound on the credibility constant, not as a measurement.

    LIVE CONSUMER (2026-09-06): ``learn/excursion_stats.SqlitePositionExcursionStore.
    estimate_coefficients`` calls this once per estimate over the per-cell κ-normalized give-back
    samples (``PositionExcursion.peak_giveback_norm_r`` — rows without a birth κ are excluded, never
    proxied) and stores the result as ``ManagementCoefficient.shrinkage_k``, which
    ``manage/charter._shrinkage_weight`` then applies to the give-back coefficient at entry time —
    the SAME quantity the k was measured on. Until at least two cells carry >= 2 normalized rows
    the result is ``None`` and the charter keeps the book value (the degenerate arm).
    """
    groups: list[tuple[float, ...]] = []
    for values in cell_samples.values():
        sample = tuple(float(value) for value in values)
        if any(not math.isfinite(value) for value in sample):
            raise ValueError("cell observations must be finite")
        if len(sample) >= 2:
            groups.append(sample)
    if len(groups) < 2:
        return None

    means = [sum(sample) / len(sample) for sample in groups]
    sizes = [len(sample) for sample in groups]
    total = sum(sizes)
    degrees_of_freedom = sum(size - 1 for size in sizes)
    epv = sum(
        sum((value - mean) ** 2 for value in sample)
        for sample, mean in zip(groups, means)
    ) / degrees_of_freedom
    weighted_grand_mean = (
        sum(size * mean for size, mean in zip(sizes, means)) / total
    )
    weighted_between = sum(
        size * (mean - weighted_grand_mean) ** 2
        for size, mean in zip(sizes, means)
    )
    denominator = total - sum(size**2 for size in sizes) / total
    if denominator <= 0:
        return None
    vhm = (weighted_between - (len(groups) - 1) * epv) / denominator
    if epv <= 0 or vhm <= 0:
        return None
    return ShrinkageEstimate(
        epv=epv,
        vhm=vhm,
        shrinkage_k=epv / vhm,
        cell_count=len(groups),
        observation_count=sum(len(sample) for sample in groups),
    )


class GraduationState(str, Enum):
    BOOTSTRAP = "bootstrap"
    ARMED_TIERED = "armed_tiered"
    DEMOTED = "demoted"


# Declared version of the record-only graduation PROOF (the walk-forward monotonicity definition
# computed by ``evaluate_graduation_candidates``). The stored ``record_monotonicity_verification``
# ``verified`` bool was always an EXTERNAL input with NO in-code producer; this is that producer,
# but in a READ-ONLY, record-only form (it writes nothing to the calibration store — see
# ``evaluate_graduation_candidates``). Bump only when the proof definition changes.
_MONOTONICITY_PROOF_VERSION = "walk-forward-shrunk-floor-v1"


@dataclass(frozen=True)
class GraduationCandidate:
    """Read-only, record-only graduation proposal for ONE cell at a point-in-time cut.

    Produced by :meth:`SqliteCalibrationStore.evaluate_graduation_candidates` WITHOUT writing any
    calibration state (no ``calibration_monotonicity`` row, no ``calibration_transitions`` row). It
    predicts EXACTLY the transition the graduation state machine (``_record_transition_if_eligible``)
    WOULD commit if this proof were later applied under 대표님 approval — but nothing here applies it.
    A consumer (the dashboard approval queue) QUOTES these fields; it never re-derives them
    (feedback_dashboard_mirror_of_bot).

    ``proposed_state`` always differs from ``current_state`` (a non-actionable cell yields no
    candidate). Every statistic is computed from the SAME ``_statistics`` / ``_data_digest`` math the
    live ``lookup`` uses — one SSOT, no dual source.
    """

    strategy_id: str
    regime: str
    side: Side
    style: str
    as_of: datetime
    current_state: str
    proposed_state: str
    eligible: bool
    monotonicity_verified: bool
    proof_cut_is_current: bool
    n_eff: float
    observation_count: int
    raw_net_r: float
    shrunk_net_r: float
    shrunk_lcb: float
    mean_cost_r: float
    band: Optional[str]
    data_digest: str
    code_digest: str
    config_digest: str
    proof_version: str
    gate_failures: tuple[str, ...]
    evidence_digest: str
    #: WHICH unit the statistics above sample — ``campaign`` / ``position`` / ``mixed`` / ``empty``
    #: (U2-1 #2 S0). A ``position`` or ``mixed`` cell is not invariant to how a campaign was legged
    #: and an approver must be able to see that. ``unrecorded`` is the honest value for a proposal
    #: payload written before this label existed; the producer below always sets a real grain.
    grain: str = "unrecorded"
    #: Episodes the statistics were folded over (``observation_count`` counts ROWS).
    episode_count: int = 0

    @property
    def cell_key(self) -> CellKey:
        return CellKey(self.strategy_id, self.regime, self.side, self.style)


# Declared semantic version of the graduation math (shrinkage form, LCB,
# n_eff estimator, band cuts, SAMPLE GRAIN). Bump ONLY when a change alters what a stored
# monotonicity proof attests to — cosmetic edits must not brick the store
# (a whole-file byte digest did exactly that: any comment change invalidated
# every persisted graduation proof).
#
# v2 (2026-09-13, U2-1 S0): the sample unit moved from one POSITION ROW to one CAMPAIGN EPISODE
# (:meth:`SqliteCalibrationStore._episodes`). Every statistic below is now folded on that grain, so
# a proof written under v1 attests to a different estimator and must not be read as current.
_CODE_DIGEST = "calibration-model-v2"

# Raised when a store instance tries to write graduation evidence after ANOTHER instance rebound the
# stored contract digests: its dials are no longer the store's dials, so the write would attach
# superseded config to permanent evidence.
_STALE_CONTRACT_ERROR = (
    "calibration contract rebound under an open store; refusing stale graduation write"
)


def _v1_data_digest(observations: Sequence[sqlite3.Row]) -> str:
    """The ``calibration-model-v1`` sample digest — one payload entry per POSITION ROW.

    Kept verbatim from the pre-episode fold (``77c8f00c^``) for ONE purpose: proving that a v1
    proof's inputs are still exactly the rows this store holds before its conclusion is re-derived
    under v2 math (#10). It is never used to judge anything — v1 evidence stays read-only.
    """
    payload = [
        {
            "closed_at": row["observed_at"],
            "cluster": row["correlation_cluster"],
            "cost_r": float(row["cost_r"]),
            "net_r": float(row["net_r"]),
            "opened_at": row["opened_at"],
            "position_id": row["position_id"],
            "source_event_ids": json.loads(row["source_event_ids"]),
        }
        for row in observations
    ]
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


#: Superseded code digests this store knows how to VERIFY and carry forward, mapped to the sample
#: digest each one computed. A digest that is not here has no reproducer, so its evidence cannot be
#: proven to describe today's rows and the store still refuses to open (#10 — the brick is the
#: correct protection; the migration is a named, verified exception to it, not an amnesty).
_LEGACY_CODE_DIGEST_REPRODUCERS = {
    "calibration-model-v1": _v1_data_digest,
}


def _config_digest(config: CalibrationConfig) -> str:
    payload = {
        "band_a_min": config.band_a_min,
        "band_b_min": config.band_b_min,
        "band_c_min": config.band_c_min,
        "minimum_cell_n_eff": config.minimum_cell_n_eff,
        "model_version": config.model_version,
        "prior_net_r": config.prior_net_r,
        "shrinkage_k": config.shrinkage_k,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


#: Upper-tail quantile the published ``cost_r_tail`` reports. UNVERIFIED PRIOR: 0.9 is chosen to
#: price the SAME tail the 04 feasibility lane prices (``ExecutionFeasibility.
#: conservative_cost_tail_r`` = spread + impact_tail + adverse_selection + gap_through), so the two
#: tails that meet in ``EdgeEstimate.net_lcb_after_execution_cost``'s ``max`` are the same kind of
#: number instead of a mean racing a tail. Revisit once a cell carries n_eff >= 100 realized costs
#: (at n < 100 the 90th percentile is itself estimated from < 10 upper-tail points).
_COST_TAIL_QUANTILE = 0.9


def _upper_order_statistic(values: Sequence[float], quantile: float) -> float:
    """The empirical ``quantile`` as an UPPER order statistic — no interpolation.

    ``sorted[ceil(q*n) - 1]`` always lands on an OBSERVED cost, so a small sample can never invent
    a cost cheaper than one that was actually paid (linear interpolation between order statistics
    would, and at n = 2 it would report a value below the worse of the two observations).
    """
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(quantile * len(ordered)) - 1)
    return ordered[max(0, index)]


#: The two sample units a cell can be measured on, and the honest label for a cell that holds
#: both. GRAIN IS NOT A DIAL — it is a FACT about the rows: a position whose campaign relation was
#: recorded is measured as part of that campaign, one with no recorded relation is measured as
#: itself. Publishing the label is what keeps the un-attributed case honest instead of silent: a
#: ``position``-grain mean is NOT split-invariant, and a consumer must be able to see that without
#: re-deriving anything (U2-1 #2 S0 — "do not fix by relaxing").
GRAIN_CAMPAIGN = "campaign"
GRAIN_POSITION = "position"
GRAIN_MIXED = "mixed"
GRAIN_EMPTY = "empty"


@dataclass(frozen=True)
class _CampaignRelation:
    """The recorded campaign relation at one knowledge cut."""

    episode_by_position: Mapping[str, str]
    parents_by_campaign: Mapping[str, frozenset[str]]
    conflicted_positions: frozenset[str]
    #: Parents the relation itself reports as having taken NO fill. A bound-but-never-filled leg
    #: has no exposure to close, so it is not an unresolved leg and must not hold its campaign out
    #: of the sample forever. A layer shape that does not report fills at all is NOT listed here —
    #: absent evidence stays fail-closed.
    unfilled_parents: frozenset[str] = frozenset()
    #: Campaigns the producer says still have unaccounted or live ORDER obligations
    #: (``order_coverage_complete`` False, or a non-empty ``pending_order_ids``). Fills alone
    #: cannot see these, so without them a closed leg of a campaign whose sibling order was still
    #: working was recorded as a finished campaign sample (astra A5 #4).
    uncovered_campaigns: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _FoldDecision:
    """Whether a position can be folded now — and when it cannot, whether waiting would help."""

    state: str  # "foldable" | "open" | "ineligible"
    reason: str
    #: The birth ``(CellKey, correlation_cluster)`` this position resolved to, present exactly when
    #: ``state == "foldable"``. Carried rather than recomputed so the admission rule and the write
    #: loop can never disagree about which cell owns the row.
    attribution: tuple[CellKey, str] | None = None


@dataclass(frozen=True)
class _CellEpisode:
    """One CAMPAIGN EPISODE — the unit every cell statistic is a sample OF (U2-1 S0).

    A campaign can be legged into many positions, and each position writes its own observation row
    carrying a RATIO (``net_r`` = its cash over its own risk). Averaging those ratios makes the
    cell's edge depend on how the campaign happened to be cut: outcomes -1, -1, +1 average -0.333,
    but slicing the winner into 100 equal-R positions moves the same cash to +0.961. This type is
    that defect's fix — members are re-summed on CASH over CASH (the aggregation
    ``learn/attribution.aggregate_trade_campaign_economics`` already uses for an actual campaign:
    realized-to-date cash over deployed risk), so the episode's value is the same number no matter
    how many rows it arrived in.

    ``position_ids`` is retained because the proof digest must bind to the exact rows folded (a
    re-legged campaign is a DIFFERENT sample even when its aggregate is identical). A singleton
    episode takes its row's stored values verbatim — no arithmetic, hence byte-identical to the
    pre-slice fold for every legacy row.
    """

    episode_id: str
    position_ids: tuple[str, ...]
    net_r: float
    cost_r: float
    opened_at: str
    observed_at: str
    available_at: str
    correlation_cluster: str
    #: ``campaign`` when the member rows carry a recorded campaign relation at this cut,
    #: ``position`` when they do not (including a campaign whose members could not be re-summed
    #: for want of their risk denominators — the aggregation did not happen, so the label may not
    #: claim it did).
    grain: str = GRAIN_POSITION


@dataclass(frozen=True)
class _CalibrationStats:
    n_eff: float
    raw_net_r: float
    mean_cost_r: float
    #: Upper-tail realized cost (``_COST_TAIL_QUANTILE`` order statistic), floored at the mean.
    #: The floor is load-bearing, not cosmetic: a heavy-tailed cost sample can put the q90 order
    #: statistic BELOW the arithmetic mean (e.g. costs 0*8 + 1 + 1000), and a "tail" cheaper than
    #: the average cost would both lie and break ``EdgeEstimate``'s LCB identity — ``net_r_lcb =
    #: gross_r_lcb - cost_r_tail`` stays <= ``net_r_mean`` exactly because tail >= mean.
    cost_r_tail: float
    shrunk_net_r: float
    shrunk_lcb: float
    #: WHICH unit these numbers are a sample of — ``campaign`` / ``position`` / ``mixed``. A
    #: ``position`` or ``mixed`` cell is not split-invariant, and saying so is the contract.
    grain: str = GRAIN_POSITION
    #: Episodes folded (NOT observation rows) — the n the grain refers to.
    episode_count: int = 0


class ShadowFillReader(Protocol):
    def read_shadow_fills(
        self, *, as_of: datetime
    ) -> tuple[ShadowFillRecord, ...]: ...


class CalibrationStore(Protocol):
    def lookup(
        self,
        cell_key: CellKey,
        now: datetime,
        *,
        scenario_id: str,
        liquidity_state: str,
        expires_at: datetime,
        capacity_notional: float,
    ) -> EdgeEstimate: ...



#: 안전 F2 — closes driven by OPERATIONS, not the setup's own thesis. A future venue-origin
#: flatten situation must be added HERE (one SSOT) or the cohort silently re-pollutes.
# 경계 판정 기록 (quant C): LIQUIDATION_IMMINENT 은 마진 기인이지만 "시장이 셋업에 불리하게
# 갔다"는 실제 증거라 포함(제외 = 상향 편향); TIME_BUDGET/SCENARIO_EXPIRED 는 "지평 안에 작동
# 안 함" 판정 그 자체라 포함(제외 = 느린 실패만 빠져 낙관 편향). 신규 venue-origin flatten 은
# 반드시 이 SSOT 에 추가 — 리터럴 비교라 누락 = 조용한 재오염.
_SYSTEM_CLOSE_REASONS = frozenset(
    {
        "kill_flatten",
        "manage:exchange_degraded_with_position",
        "manage:protection_debt",
    }
)
#: 공개 별칭 (grok T5 S1, 2026-08-04): replay 성적표가 같은 코호트 위생을 공유한다 —
#: 학습 셀 분모와 백테 성적 분모가 다른 제외 집합을 쓰면 같은 런의 두 수치가 비교 불능.
SYSTEM_CLOSE_REASONS = _SYSTEM_CLOSE_REASONS


class SqliteCalibrationStore:
    """Durable point-in-time cell observations and graduation evidence."""

    def __init__(
        self,
        path: str | Path,
        *,
        config: CalibrationConfig | None = None,
        capture_manifest: SqliteCaptureCompletenessManifest | None = None,
        capture_runtime_id: str | None = None,
        knowledge_clock=None,
    ) -> None:
        self._path = str(path)
        self._config = config or CalibrationConfig()
        self._config_digest = _config_digest(self._config)
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._reported_birth_rejections: set[str] = set()
        self._reported_episode_degradations: set[str] = set()
        self._reported_incomplete_campaigns: set[str] = set()
        self._capture_coordinator = (
            None
            if capture_manifest is None
            else CaptureCoordinator(
                capture_manifest,
                runtime_id=capture_runtime_id,
                worker="calibration-outcome",
            )
        )
        with self._connect() as connection:
            # OUTCOME completeness receipts must be created in the same source WAL before bootstrap
            # attempts a restart reconciliation.  Creating the table only on the first completed
            # outcome would make a fresh runtime fail during assembly with ``no such table``.
            install_capture_receipt_schema(connection)
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS calibration_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calibration_observations (
                    position_id TEXT PRIMARY KEY,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    net_r REAL NOT NULL,
                    cost_r REAL NOT NULL,
                    opened_at TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    correlation_cluster TEXT NOT NULL,
                    source_event_ids TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calibration_outcome_revisions_v2 (
                    revision_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    source_event_ids TEXT NOT NULL,
                    source_event_digest TEXT NOT NULL,
                    source_economics_json TEXT,
                    economics_json TEXT NOT NULL,
                    economics_digest TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    written_at TEXT NOT NULL,
                    visible_at TEXT,
                    schema_version INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_calibration_outcome_revision_cut
                    ON calibration_outcome_revisions_v2 (position_id, available_at, written_at);
                -- AVAILABILITY-STAMPED SUPPLEMENTS (U2-1 #1 S0, 2026-09-13 — additive).
                -- ``risk_cash``/``episode_id`` can become knowable AFTER the observation row was
                -- written (the campaign relation is recorded by another plane and read at a later
                -- fold cut). Writing them back onto the row kept the row's original
                -- ``available_at``, so knowledge that arrived at T2 silently rewrote what a T1
                -- query answered — two independent samples averaging 0R became one 0.8R campaign
                -- episode AT T1. A supplement carries its OWN availability and is applied only to
                -- cuts at or after it, so every past answer stays the answer that was true then.
                CREATE TABLE IF NOT EXISTS calibration_observation_supplements_v1 (
                    supplement_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    episode_id TEXT,
                    risk_cash REAL,
                    available_at TEXT NOT NULL,
                    written_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_calibration_observation_supplement_cut
                    ON calibration_observation_supplements_v1 (position_id, available_at);
                CREATE TABLE IF NOT EXISTS calibration_admissions_v1 (
                    admission_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    admitted INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    written_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_calibration_admission_cut
                    ON calibration_admissions_v1 (position_id, available_at);
                -- Receipt of a verified legacy-code-digest migration (#10 S1). One row per
                -- accepted migration; the absence of a row is itself evidence that a store's
                -- evidence was never re-derived.
                CREATE TABLE IF NOT EXISTS calibration_code_migrations_v1 (
                    migration_id TEXT PRIMARY KEY,
                    from_code_digest TEXT NOT NULL,
                    to_code_digest TEXT NOT NULL,
                    migrated_at TEXT NOT NULL,
                    proofs_verified INTEGER NOT NULL,
                    proofs_derived INTEGER NOT NULL,
                    transitions_verified INTEGER NOT NULL,
                    transitions_derived INTEGER NOT NULL,
                    receipt_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calibration_monotonicity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    verified INTEGER NOT NULL,
                    data_as_of TEXT NOT NULL,
                    data_digest TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    UNIQUE (
                        strategy_id, regime, side, style,
                        observed_at, evidence_digest
                    )
                );
                CREATE TABLE IF NOT EXISTS calibration_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_id TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    side TEXT NOT NULL,
                    style TEXT NOT NULL,
                    state TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    data_digest TEXT NOT NULL,
                    config_digest TEXT NOT NULL,
                    UNIQUE (
                        strategy_id, regime, side, style,
                        state, observed_at, evidence_digest
                    )
                );
                """
            )
            outcome_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(calibration_outcome_revisions_v2)"
                )
            }
            if "visible_at" not in outcome_columns:
                connection.execute(
                    "ALTER TABLE calibration_outcome_revisions_v2 ADD COLUMN visible_at TEXT"
                )
            if "source_economics_json" not in outcome_columns:
                connection.execute(
                    "ALTER TABLE calibration_outcome_revisions_v2 "
                    "ADD COLUMN source_economics_json TEXT"
                )
            # PIT 가용시계 승격 (codex S0 봉합, 2026-08-05 — additive): ``observed_at`` 은
            # EVENT 시각이고, 섀도우 gap back-fill 은 몇 시간 전 bar 시각으로 체결을 소급
            # 스탬프한다(execute/shadow.py) — 그 결과가 "언제 알려졌는가"(availability)는
            # 별도 축이다. 이 컬럼 없이는 늦게 접힌 backdated 체결이 과거 cut 의 proof 에
            # 소급 편입돼 walk-forward 단조성이 미래 정보를 본다(학습 lookahead).
            # 레거시 row 백필 = observed_at(가용시각 미기록 역사에 대한 최선의 보수 근사 —
            # 종전 거동과 byte-identical); 신규 row 는 fold 시각이 진실을 기록한다.
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(calibration_observations)"
                ).fetchall()
            }
            if "available_at" not in columns:
                connection.execute(
                    "ALTER TABLE calibration_observations ADD COLUMN available_at TEXT"
                )
                connection.execute(
                    "UPDATE calibration_observations SET available_at = observed_at "
                    "WHERE available_at IS NULL"
                )
            # SPLIT-INVARIANT SAMPLE GRAIN (U2-1 S0, 2026-09-13 — additive, no backfill).
            # ``net_r``/``cost_r`` are RATIOS, and a mean of ratios is not invariant to how the same
            # cash was cut into rows: three independent outcomes -1, -1, +1 average -0.333, but
            # slicing the winner into 100 equal-R positions moves that mean to +0.961 — the cell's
            # edge becomes a function of how the campaign happened to be legged.  Two columns fix
            # the grain instead of patching the estimator:
            #   * ``risk_cash``  = SUM(exit ``initial_risk_cash``), the denominator both ratios were
            #     divided by, so members of one episode can be re-summed on CASH (numerator) over
            #     CASH (denominator) exactly as ``learn/attribution`` aggregates a campaign.
            #   * ``episode_id`` = the campaign this position belongs to when the campaign relation
            #     is recorded, else NULL = "this position IS its own episode" (the pre-slice grain).
            # Legacy rows stay NULL and are therefore singleton episodes whose statistics are
            # byte-identical to the pre-slice fold — nothing is imputed backwards.
            for column, declaration in (
                ("risk_cash", "REAL"),
                ("episode_id", "TEXT"),
            ):
                if column not in columns:
                    connection.execute(
                        "ALTER TABLE calibration_observations "
                        f"ADD COLUMN {column} {declaration}"
                    )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_calibration_observation_episode "
                "ON calibration_observations (episode_id)"
            )
            # EVIDENCE NAMESPACE (#10 S1, additive). ``calibration_transitions`` always carried the
            # code digest it was computed under; the proof table did not, so a v1 proof and its v2
            # re-derivation were indistinguishable rows. Existing rows are stamped with the digest
            # the store CURRENTLY declares — they were written under it by definition — and every
            # read below is namespaced, so a migration can keep superseded evidence without it ever
            # being read as current.
            monotonicity_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(calibration_monotonicity)"
                )
            }
            if "code_digest" not in monotonicity_columns:
                connection.execute(
                    "ALTER TABLE calibration_monotonicity ADD COLUMN code_digest TEXT"
                )
            # MIGRATION LINEAGE (astra A5 #6, additive). A re-judgement is stamped when it was
            # made; these columns say WHICH superseded decision it re-judges, so the pair can be
            # read together without either one pretending to be the other.
            transition_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(calibration_transitions)"
                )
            }
            for column in ("migrated_from_code_digest", "migrated_from_observed_at"):
                if column not in transition_columns:
                    connection.execute(
                        f"ALTER TABLE calibration_transitions ADD COLUMN {column} TEXT"
                    )
            declared = connection.execute(
                "SELECT value FROM calibration_metadata WHERE key = ?",
                ("calibration_code_digest",),
            ).fetchone()
            connection.execute(
                "UPDATE calibration_monotonicity SET code_digest = ? WHERE code_digest IS NULL",
                (_CODE_DIGEST if declared is None else declared["value"],),
            )
            self._bind_store_contract(connection)

    @staticmethod
    def _committed_evidence_count(connection: sqlite3.Connection) -> int:
        """Rows whose meaning DEPENDS on the code/config digests: proofs and transitions.

        ``calibration_observations`` is deliberately excluded — a recorded net-R/cost-R is a raw
        point-in-time fact of what the shadow lane filled, independent of every dial in
        :class:`CalibrationConfig`.
        """
        return int(
            connection.execute(
                "SELECT ("
                " SELECT COUNT(*) FROM calibration_transitions"
                ") + ("
                " SELECT COUNT(*) FROM calibration_monotonicity"
                ")"
            ).fetchone()[0]
        )

    @property
    def config_digest(self) -> str:
        """The contract digest of THIS store's dials — what evidence written now is bound to.

        Read by any plane that persists derived graduation artefacts (the proposals store) so a
        consumer can refuse rows produced under superseded dials.
        """
        return self._config_digest

    @property
    def code_digest(self) -> str:
        """The declared graduation-math version this store computes with."""
        return _CODE_DIGEST

    def _contract_is_bound(self, connection: sqlite3.Connection) -> bool:
        """Compare-and-swap guard for graduation writes — evaluated INSIDE the writing transaction.

        The rebind below is keyed on "no evidence was ever committed", which is a fact about the
        store at the moment the digest is read. That is not enough on its own: an OLDER store
        instance can still be alive with its own dials, and after another instance rebinds, the old
        one would happily commit a proof/transition computed under the SUPERSEDED config — the
        armed cell then carries dials that no longer exist anywhere (reproduced: a rebound store
        showing the new metadata digest alongside a transition armed at the old n_eff floor).
        Checking at read/boot time cannot catch that, because the divergence appears afterwards.
        So every evidence write re-verifies the binding immediately before it writes, holding the
        same write lock (``BEGIN IMMEDIATE``) that a rebind would need: a stale instance dies
        instead of recording.
        """
        stored = {
            row["key"]: row["value"]
            for row in connection.execute(
                "SELECT key, value FROM calibration_metadata WHERE key IN (?, ?)",
                ("calibration_code_digest", "calibration_config_digest"),
            )
        }
        return (
            stored.get("calibration_code_digest") == _CODE_DIGEST
            and stored.get("calibration_config_digest") == self._config_digest
        )

    def _bind_store_contract(self, connection: sqlite3.Connection) -> None:
        expected = {
            "calibration_code_digest": _CODE_DIGEST,
            "calibration_config_digest": self._config_digest,
        }
        committed = self._committed_evidence_count(connection)
        migrated_code_digest = False
        if committed:
            stored_code = connection.execute(
                "SELECT value FROM calibration_metadata WHERE key = ?",
                ("calibration_code_digest",),
            ).fetchone()
            if stored_code is not None and stored_code["value"] != _CODE_DIGEST:
                # A store holding real proofs under superseded math must not simply rebind (its
                # evidence would silently be read as current) and must not simply brick either (a
                # live runtime then cannot boot at all). Verify that today's rows still reproduce
                # every legacy proof's inputs, carry the conclusions forward into this version's
                # namespace, leave the old evidence untouched, and only then let the rebind below
                # proceed. A failure raises with the missing input named (#10).
                migrated_code_digest = self._migrate_legacy_code_digest(
                    connection, from_digest=str(stored_code["value"])
                )
        for key, value in expected.items():
            existing = connection.execute(
                "SELECT value FROM calibration_metadata WHERE key = ?", (key,)
            ).fetchone()
            if existing is None:
                if committed:
                    raise ValueError(
                        "legacy calibration graduation evidence lacks contract digest"
                    )
                connection.execute(
                    "INSERT INTO calibration_metadata (key, value) VALUES (?, ?)",
                    (key, value),
                )
            elif existing["value"] != value:
                label = "config" if key.endswith("config_digest") else "code"
                if committed and not (label == "code" and migrated_code_digest):
                    raise ValueError(f"calibration {label} digest mismatch")
                # Nothing was ever committed under the stored digest, so it attests to nothing and a
                # re-theorised dial must not make the runtime unbootable (C3 raised the per-cell
                # floor 20 -> 100 against a live store holding observations but zero proofs). The
                # instant any proof or transition exists the digest is load-bearing again and the
                # branch above refuses unless a verified migration has just carried that evidence
                # forward. Loud, not silent: the rebind is a warning in the log.
                logger.warning(
                    "calibration %s digest rebound (%s): %s -> %s",
                    label,
                    "migrated committed evidence"
                    if label == "code" and migrated_code_digest
                    else "no graduation evidence committed",
                    existing["value"],
                    value,
                )
                connection.execute(
                    "UPDATE calibration_metadata SET value = ? WHERE key = ?",
                    (value, key),
                )

    def _migrate_legacy_code_digest(
        self, connection: sqlite3.Connection, *, from_digest: str
    ) -> bool:
        """Carry committed evidence from a superseded code digest into this version's namespace.

        Three properties, in this order, or nothing happens at all:

        1. **VERIFIED.** Every legacy proof and transition names a cut and the sample digest it was
           computed over. Each is recomputed from the rows this store holds NOW, with the legacy
           version's own digest function. A single mismatch aborts with the input named — the
           store keeps refusing to open rather than re-deriving a conclusion from inputs that are
           not the ones the evidence was about.
        2. **NON-DESTRUCTIVE.** Legacy rows are never updated or deleted. They stay queryable under
           their own ``code_digest`` and are invisible to every current read.
        3. **RE-DERIVED, NOT COPIED.** The v2 conclusion is recomputed by this version's math on
           the same cut. A cell the owner armed stays armed only if the CURRENT gates still pass;
           otherwise it lands DEMOTED. Demotion is the conservative direction and needs no
           approval, while no automatic path may ARM a cell the owner never approved — a legacy
           DEMOTED/absent state is therefore never promoted here.

        Returns ``False`` when the stored digest has no registered reproducer, leaving the caller
        to refuse exactly as before.
        """
        reproduce = _LEGACY_CODE_DIGEST_REPRODUCERS.get(from_digest)
        if reproduce is None:
            return False
        proofs = connection.execute(
            "SELECT * FROM calibration_monotonicity WHERE code_digest = ? "
            "ORDER BY id",
            (from_digest,),
        ).fetchall()
        transitions = connection.execute(
            "SELECT * FROM calibration_transitions WHERE code_digest = ? ORDER BY id",
            (from_digest,),
        ).fetchall()
        if not proofs and not transitions:
            return False

        def cell_of(row: sqlite3.Row) -> CellKey:
            return CellKey(
                row["strategy_id"], row["regime"], Side(row["side"]), row["style"]
            )

        def verify(row: sqlite3.Row, kind: str, cut_column: str) -> None:
            cell_key = cell_of(row)
            cut = datetime.fromisoformat(row[cut_column])
            observations = self._observations(connection, cell_key, cut)
            actual = reproduce(observations)
            if actual != row["data_digest"]:
                raise ValueError(
                    f"calibration {from_digest} evidence cannot be re-derived under "
                    f"{_CODE_DIGEST}: missing input for the {kind} of cell "
                    f"{row['strategy_id']}/{row['regime']}/{row['side']}/{row['style']} "
                    f"at {row[cut_column]} — the {len(observations)} observation row(s) this "
                    f"store holds at that cut digest to {actual}, but the committed proof binds "
                    f"{row['data_digest']}. Restore the observations that proof was computed over "
                    "before upgrading."
                )

        for proof in proofs:
            verify(proof, "monotonicity proof", "data_as_of")
        for transition in transitions:
            verify(transition, "graduation transition", "observed_at")

        # Each legacy proof carries TWO clocks: ``data_as_of`` (the sample it judged) and
        # ``observed_at`` (when it was recorded). The re-derivation must reuse BOTH — recomputing
        # at ``observed_at`` would silently judge a LATER, possibly larger sample than the evidence
        # being carried forward was ever about.
        cuts: dict[tuple[str, str, str, str], set[tuple[str, str]]] = {}
        for proof in proofs:
            cuts.setdefault(self._key_values(cell_of(proof)), set()).add(
                (proof["data_as_of"], proof["observed_at"])
            )
        derived_proofs = 0
        for key_values, proof_cuts in cuts.items():
            cell_key = CellKey(key_values[0], key_values[1], Side(key_values[2]), key_values[3])
            for data_as_of, observed_at in sorted(proof_cuts):
                cut = datetime.fromisoformat(data_as_of)
                observations = self._observations(connection, cell_key, cut)
                data_digest = self._data_digest(observations)
                monotonic = self._walk_forward_monotonic(connection, cell_key, observations)
                stats = self._statistics(observations)
                eligible = (
                    monotonic
                    and stats is not None
                    and stats.n_eff >= self._config.minimum_cell_n_eff
                    and stats.shrunk_net_r >= self._config.band_c_min
                    and stats.shrunk_lcb > 0
                )
                evidence_digest = self._proof_evidence_digest(
                    cell_key=cell_key,
                    data_digest=data_digest,
                    monotonicity_verified=monotonic,
                    eligible=eligible,
                    proposed_state=(
                        GraduationState.ARMED_TIERED.value
                        if eligible
                        else GraduationState.DEMOTED.value
                    ),
                )
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO calibration_monotonicity (
                        strategy_id, regime, side, style,
                        verified, data_as_of, data_digest, observed_at, evidence_digest,
                        code_digest
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        *key_values,
                        int(monotonic),
                        data_as_of,
                        data_digest,
                        observed_at,
                        evidence_digest,
                        _CODE_DIGEST,
                    ),
                )
                derived_proofs += cursor.rowcount
        migrated_at = self._knowledge_clock()
        _aware(migrated_at, "knowledge_clock")
        migrated_stamp = _timestamp(migrated_at)
        derived_transitions = 0
        # LATEST = TIME-LATEST, NOT LAST-INSERTED (astra A5 #5, S1). ``transitions`` is read in
        # ``id`` order for verification; taking its last row per cell made a late-inserted but
        # EARLIER-observed row win, so ``ARMED@10:00 -> DEMOTED@10:01 -> late ARMED@10:00:30``
        # resurrected the arm with no new approval. The migration's rule must be the normal
        # reader's (``_latest_transition``): ``observed_at DESC, id DESC``.
        latest_legacy: dict[tuple[str, str, str, str], sqlite3.Row] = {}
        for transition in sorted(
            transitions, key=lambda row: (row["observed_at"], row["id"])
        ):
            latest_legacy[self._key_values(cell_of(transition))] = transition
        for key_values, transition in latest_legacy.items():
            if transition["state"] not in (
                GraduationState.ARMED_TIERED.value,
                GraduationState.DEMOTED.value,
            ):
                continue
            cell_key = CellKey(key_values[0], key_values[1], Side(key_values[2]), key_values[3])
            cut = datetime.fromisoformat(transition["observed_at"])
            proof = self._latest_monotonicity(connection, cell_key, cut)
            observations = self._observations(connection, cell_key, cut)
            data_digest = self._data_digest(observations)
            stats = self._statistics(observations)
            still_eligible = (
                proof is not None
                and bool(proof["verified"])
                and proof["data_digest"] == data_digest
                and stats is not None
                and stats.n_eff >= self._config.minimum_cell_n_eff
                and stats.shrunk_net_r >= self._config.band_c_min
                and stats.shrunk_lcb > 0
            )
            state = (
                GraduationState.ARMED_TIERED.value
                if transition["state"] == GraduationState.ARMED_TIERED.value
                and still_eligible
                else GraduationState.DEMOTED.value
            )
            # THE RE-JUDGEMENT IS ITS OWN EVENT (astra A5 #6, S1). Copying v1's ``observed_at``
            # made a decision reached at migration time readable as if it had been made hours
            # earlier — a read at 10:01 returned a DEMOTED that was written at 12:00. The v1 row
            # keeps its own time (read-only, its own namespace) and this row is stamped when the
            # re-judgement actually happened, carrying lineage back to the decision it re-judges.
            # A v2 read before the migration therefore sees no v2 decision, which is the truth.
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO calibration_transitions (
                    strategy_id, regime, side, style,
                    state, observed_at, evidence_digest,
                    code_digest, data_digest, config_digest,
                    migrated_from_code_digest, migrated_from_observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    *key_values,
                    state,
                    migrated_stamp,
                    transition["evidence_digest"]
                    if proof is None
                    else proof["evidence_digest"],
                    _CODE_DIGEST,
                    data_digest,
                    self._config_digest,
                    from_digest,
                    transition["observed_at"],
                ),
            )
            derived_transitions += cursor.rowcount
            if state != transition["state"]:
                logger.warning(
                    "calibration cell %s/%s/%s/%s was %s under %s and does not pass the %s "
                    "gates on the same cut - carried forward as %s",
                    *key_values,
                    transition["state"],
                    from_digest,
                    _CODE_DIGEST,
                    state,
                )
        receipt = {
            "config_digest": self._config_digest,
            "from_code_digest": from_digest,
            "migrated_at": migrated_stamp,
            "proofs_derived": derived_proofs,
            "proofs_verified": len(proofs),
            "to_code_digest": _CODE_DIGEST,
            "transitions_derived": derived_transitions,
            "transitions_verified": len(transitions),
        }
        receipt_json = json.dumps(
            receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO calibration_code_migrations_v1 (
                migration_id, from_code_digest, to_code_digest, migrated_at,
                proofs_verified, proofs_derived, transitions_verified, transitions_derived,
                receipt_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                hashlib.sha256(receipt_json.encode()).hexdigest(),
                from_digest,
                _CODE_DIGEST,
                _timestamp(migrated_at),
                len(proofs),
                derived_proofs,
                len(transitions),
                derived_transitions,
                receipt_json,
            ),
        )
        logger.warning(
            "calibration evidence migrated %s -> %s: verified %d proof(s) and %d transition(s), "
            "derived %d proof(s) and %d transition(s); legacy rows retained read-only",
            from_digest,
            _CODE_DIGEST,
            len(proofs),
            len(transitions),
            derived_proofs,
            derived_transitions,
        )
        return True

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @staticmethod
    def _key_values(cell_key: CellKey) -> tuple[str, str, str, str]:
        if not isinstance(cell_key, CellKey):
            raise TypeError("cell_key must be a CellKey")
        return (
            cell_key.strategy_id,
            cell_key.regime,
            cell_key.side.value,
            cell_key.style,
        )

    @staticmethod
    def _is_append_only_growth(stored_event_ids: str, current_event_ids: str) -> bool:
        """True iff ``current`` is the stored event list with MORE events appended after it.

        The narrow, provable "the position kept filling past its own reconciliation" case: the stored
        ids must be an exact PREFIX of the current ids (same events, same order, then extras). That
        rules out a reordering, a substitution, or a vanished event — any of which is genuine
        corruption of a point-in-time fact and must still fail closed. Malformed JSON is likewise not
        growth (fail closed).
        """
        try:
            stored = json.loads(stored_event_ids)
            current = json.loads(current_event_ids)
        except (TypeError, ValueError):
            return False
        if not isinstance(stored, list) or not isinstance(current, list):
            return False
        return len(current) > len(stored) and current[: len(stored)] == stored

    @staticmethod
    def _fill_key(fill: ShadowFillRecord) -> CellKey | None:
        if (
            fill.strategy_id is None
            or fill.regime is None
            or fill.position_side is None
            or fill.style is None
        ):
            return None
        return CellKey(
            fill.strategy_id,
            fill.regime,
            fill.position_side,
            fill.style,
        )

    @classmethod
    def _birth_attribution(
        cls, position_fills: list[ShadowFillRecord]
    ) -> tuple[CellKey, str] | None:
        """Resolve immutable position attribution from ENTRY facts only.

        Every fill carries the CellKey used by THAT order's approval. An ADD is deliberately
        re-approved against the current market regime, so its approval key may differ from the
        position's birth key without corrupting the lifecycle. Calibration attribution is instead
        fixed by the ENTRY order facts available when exposure was first opened. Later fills remain
        in ``source_event_ids`` and in the economic fold, but can never relabel the outcome.

        Multi-fill ENTRY executions are valid only when every ENTRY fragment agrees on one complete
        CellKey and one correlation cluster. Missing or conflicting birth facts abstain fail-closed;
        no ADD/exit/current-market fallback is allowed because that would introduce lookahead.
        """
        entry_fills = tuple(
            fill for fill in position_fills if fill.action is OrderAction.ENTRY
        )
        if not entry_fills:
            return None
        keys = {key for key in (cls._fill_key(fill) for fill in entry_fills) if key}
        if len(keys) != 1 or any(cls._fill_key(fill) is None for fill in entry_fills):
            return None
        clusters = {
            fill.correlation_cluster
            for fill in entry_fills
            if fill.correlation_cluster is not None
        }
        if len(clusters) != 1 or any(
            fill.correlation_cluster is None for fill in entry_fills
        ):
            return None
        return next(iter(keys)), next(iter(clusters))

    @classmethod
    def _birth_attribution_failure(cls, position_fills: list[ShadowFillRecord]) -> str:
        entry_fills = tuple(
            fill for fill in position_fills if fill.action is OrderAction.ENTRY
        )
        if not entry_fills:
            return "missing_birth_entry"
        keys = tuple(cls._fill_key(fill) for fill in entry_fills)
        if any(key is None for key in keys):
            return "incomplete_birth_cell_key"
        if len(set(keys)) != 1:
            return "conflicting_birth_cell_key"
        clusters = tuple(fill.correlation_cluster for fill in entry_fills)
        if any(cluster is None for cluster in clusters):
            return "incomplete_birth_cluster"
        if len(set(clusters)) != 1:
            return "conflicting_birth_cluster"
        return "unknown_birth_attribution_failure"

    @staticmethod
    def _campaign_relation(
        reader: ShadowFillReader, *, as_of: datetime
    ) -> "_CampaignRelation":
        """The recorded campaign relation at ``as_of`` — the fold's aggregation grain AND its unit.

        OPTIONAL CAPABILITY, not a new dependency: the production reader IS the effect store
        (``app/bootstrap.py`` passes ``shadow_fill_reader=effect_store``), which owns the recorded
        campaign relation through ``read_trade_campaigns``; a reader without it (every unit
        assembly, and a runtime whose campaign tables were never installed) yields an empty
        relation and every position is its own episode at an explicitly labelled ``position``
        grain, which is exactly the pre-slice fold. The projection is read at the SAME ``as_of``
        cut as the fills, so a campaign edge that was not yet visible cannot retro-group an older
        observation.

        ``parents`` carries the campaign's FULL declared membership, including parents that have
        not closed (or have not filled at all). The sample unit is the whole campaign, so knowing
        who is missing is what makes "all parents or none" decidable (U2-1 #2 S0) — folding only
        the legs that happened to close first samples the campaign's early exits, not the campaign.

        A position claimed by two campaigns is corruption of a physical relation. It is NOT
        demoted to its own episode (that would silently publish a campaign leg as an independent
        sample); it is dropped from the attribution and both claiming campaigns lose coverage, so
        every affected row stays out until the relation is repaired.
        """
        read = getattr(reader, "read_trade_campaigns", None)
        if read is None:
            return _CampaignRelation({}, {}, frozenset())
        mapping: dict[str, str] = {}
        parents: dict[str, set[str]] = {}
        conflicts: set[str] = set()
        # parent -> per-layer fill evidence: True (this layer reports fills), False (it reports
        # none), None (the layer shape does not say, so nothing may be concluded).
        fill_evidence: dict[str, list[bool | None]] = {}
        uncovered: set[str] = set()
        for campaign in read(as_of=as_of):
            campaign_id = campaign.get("trade_campaign_id")
            if not isinstance(campaign_id, str) or not campaign_id.strip():
                continue
            # ORDER OBLIGATIONS, NOT JUST FILLS (astra A5 #4, S1). ``fill_ids`` cannot tell a
            # CANCELLED empty leg from one whose order is still working, and the producer already
            # answers that question (``infra/trade_campaign_ledger._campaign_order_coverage``):
            # ``order_coverage_complete`` False means the obligations could not be accounted at
            # all, and a non-empty ``pending_order_ids`` means orders are still live. Either way
            # the campaign is not a finished sample. An OLDER projection shape that carries
            # neither key says nothing about orders, so the fills rule decides alone as before —
            # the production producer always emits both.
            coverage_complete = campaign.get("order_coverage_complete", None)
            pending_orders = campaign.get("pending_order_ids", None)
            if coverage_complete is not None and (
                not coverage_complete or bool(pending_orders)
            ):
                uncovered.add(campaign_id)
            members = parents.setdefault(campaign_id, set())
            for layer in campaign.get("layers", ()) or ():
                parent = layer.get("parent_position_id")
                if not isinstance(parent, str) or not parent.strip():
                    continue
                members.add(parent)
                fill_ids = layer.get("fill_ids", None)
                fill_evidence.setdefault(parent, []).append(
                    None if fill_ids is None else bool(fill_ids)
                )
                existing = mapping.get(parent)
                if existing is not None and existing != campaign_id:
                    conflicts.add(parent)
                mapping[parent] = campaign_id
        for parent in conflicts:
            logger.warning(
                "calibration episode grain: position %s is claimed by more than one campaign - "
                "excluded from the sample until the relation is repaired",
                parent,
            )
            mapping.pop(parent, None)
        return _CampaignRelation(
            episode_by_position=mapping,
            parents_by_campaign={
                campaign_id: frozenset(members)
                for campaign_id, members in parents.items()
            },
            conflicted_positions=frozenset(conflicts),
            # No layer reports a fill and every layer DID report (no unknowns) -> the parent never
            # took exposure. Any unknown leaves the parent off this list (fail-closed).
            unfilled_parents=frozenset(
                parent
                for parent, evidence in fill_evidence.items()
                if evidence and all(item is False for item in evidence)
            ),
            uncovered_campaigns=frozenset(uncovered),
        )

    def _fold_decision(
        self, position_id: str, position_fills: Sequence[ShadowFillRecord]
    ) -> "_FoldDecision":
        """Can this position be folded into a cell right now, and if not, is it OPEN or UNUSABLE?

        Single SSOT for the fold's admission rules, because the campaign gate and the capture
        expectation both have to agree with the write loop about who is in this fold — a position
        the gate excludes must not leave a dangling capture attempt behind.

        ``open`` means "not finished yet, ask again later" (still exposed, or an exit whose venue
        settlement has not landed). ``ineligible`` means "this outcome can never be a clean sample"
        (a policy exclusion, a broken lifecycle, missing economics, unusable birth attribution).
        The distinction is what lets a campaign wait for a running leg while refusing outright when
        a leg can never be measured.
        """
        entries = tuple(
            fill
            for fill in position_fills
            if fill.action in (OrderAction.ENTRY, OrderAction.ADD)
        )
        exits = tuple(
            fill
            for fill in position_fills
            if fill.action in (OrderAction.REDUCE, OrderAction.PROTECT)
        )
        # B3-① (aibrain 측정위생, 2026-07-27): a position closed by a SYSTEM event is not evidence
        # about the SETUP's edge — an operational trigger closes winners and losers alike, so
        # folding it poisons the cell the graduation gate reads. SSOT set (안전 F2): kill flatten +
        # the venue/observation-health flatten. NOT in the set: LIQUIDATION_IMMINENT (a real setup
        # failure — excluding it would bias cells upward). Legacy rows (close_reason None) stay
        # INCLUDED — byte-identical history; the filter bites only on lineage-carrying fills.
        if any(fill.close_reason in _SYSTEM_CLOSE_REASONS for fill in exits):
            # quant D-①: a POLICY exclusion (unlike the integrity skips below) must be countable —
            # kill trips on loss thresholds, so the excluded set is loss-biased and the cell
            # cohort's representativeness needs this audit trail.
            return _FoldDecision("ineligible", "system_close")
        if not entries:
            return _FoldDecision("ineligible", "no_entry_fill")
        entry_quantity = sum(fill.quantity for fill in entries)
        if entry_quantity <= 0:
            return _FoldDecision("ineligible", "non_positive_entry_quantity")
        if not exits:
            return _FoldDecision("open", "no_exit_fill")
        exit_quantity = sum(fill.quantity for fill in exits)
        # Shared closure tolerance (learn/attribution.py) — under-exit means the position is still
        # open; over-exit means an inconsistent lifecycle. Either way it must never bias cell
        # statistics, but only the first one can be cured by waiting.
        if not quantity_reconciles(exit_quantity, entry_quantity):
            if exit_quantity < entry_quantity:
                return _FoldDecision("open", "exit_quantity_incomplete")
            return _FoldDecision("ineligible", "over_exit")
        if any(not fill.funding_complete for fill in exits):
            return _FoldDecision("open", "funding_incomplete")
        if any(
            fill.net_r is None
            or fill.net_pnl is None
            or not math.isfinite(fill.initial_risk_cash)
            or fill.initial_risk_cash <= 0
            for fill in exits
        ):
            return _FoldDecision("ineligible", "missing_exit_economics")
        birth_attribution = self._birth_attribution(list(position_fills))
        if birth_attribution is None:
            reason = self._birth_attribution_failure(list(position_fills))
            if position_id not in self._reported_birth_rejections:
                logger.warning(
                    "calibration_birth_attribution_rejected position_id=%s reason=%s",
                    position_id,
                    reason,
                )
                self._reported_birth_rejections.add(position_id)
            return _FoldDecision("ineligible", reason)
        return _FoldDecision("foldable", "foldable", birth_attribution)

    def _campaign_blocked_positions(
        self,
        relation: "_CampaignRelation",
        decisions: Mapping[str, "_FoldDecision"],
    ) -> frozenset[str]:
        """Positions held out because their CAMPAIGN is not yet a complete, covered sample.

        A campaign enters the sample only when every parent it declares is foldable in this very
        fold — all of it or none of it. Two failure modes, deliberately reported differently:

        * ``open`` — a parent is still running (or has not filled yet). Normal and transient: the
          campaign folds whole at the cut its last parent closes, so this is a WAIT, not a drop.
        * ``coverage`` — a parent closed but can never be measured (policy exclusion, broken
          lifecycle, missing economics). The campaign's realized cash can never be attributed in
          full, so folding the survivors would publish a partial campaign as a whole one.

        SCOPE: this gate decides what gets RECORDED. A row folded before any campaign claimed it is
        already a recorded point-in-time fact and is not retracted when a relation arrives later —
        un-recording it would be the same defect as the ``COALESCE`` backfill, a later fact
        rewriting an earlier answer. Such a row stays in the sample at an explicitly ``position``
        grain until its campaign completes. The ordering is narrow in production because
        ``infra/trade_campaign_ledger.bind_campaign_order`` writes the layer at order binding, i.e.
        before the fill this fold reads.
        """
        blocked: set[str] = set(relation.conflicted_positions)
        for campaign_id, parents in relation.parents_by_campaign.items():
            present = {
                parent for parent in parents if decisions.get(parent) is not None
            }
            if not present:
                continue  # nothing of this campaign is in this fold at all
            # A parent the relation reports no fills for never took exposure, so it is not an
            # unresolved leg; anything else absent from this fold IS one.
            missing = parents - present - relation.unfilled_parents
            unusable = {
                parent
                for parent in present
                if decisions[parent].state == "ineligible"
                # A parent two campaigns both claim cannot be attributed to EITHER of them, so
                # both lose coverage — otherwise the siblings would fold as a campaign that is
                # silently missing a leg, which is the same partial-campaign defect.
                or parent in relation.conflicted_positions
            }
            waiting = {
                parent for parent in present if decisions[parent].state == "open"
            }
            uncovered = campaign_id in relation.uncovered_campaigns
            if not missing and not unusable and not waiting and not uncovered:
                continue
            blocked |= present
            if unusable:
                marker = f"{campaign_id}:coverage"
                if marker not in self._reported_incomplete_campaigns:
                    self._reported_incomplete_campaigns.add(marker)
                    logger.warning(
                        "calibration campaign %s excluded from the sample: %d of %d parents "
                        "cannot be measured (%s) - a partial campaign is not a campaign outcome",
                        campaign_id,
                        len(unusable),
                        len(parents),
                        ", ".join(
                            sorted(
                                "claimed_by_multiple_campaigns"
                                if parent in relation.conflicted_positions
                                else decisions[parent].reason
                                for parent in unusable
                            )
                        ),
                    )
            else:
                logger.debug(
                    "calibration campaign %s not yet complete: %d parent(s) still open, "
                    "%d not present at this cut, order coverage outstanding=%s",
                    campaign_id,
                    len(waiting),
                    len(missing),
                    uncovered,
                )
        return frozenset(blocked)

    def refresh_from_shadow_fills(
        self, reader: ShadowFillReader, *, as_of: datetime
    ) -> int:
        """Fold live completed positions and run the normal graduation state evaluation."""
        return self._fold_shadow_fills(reader, as_of=as_of, record_transitions=True)

    def recover_observations_from_shadow_fills(
        self, reader: ShadowFillReader, *, as_of: datetime
    ) -> int:
        """Backfill completed observations without touching proof/transition state.

        Recovery changes the historical sample cut. It must therefore be observation-only: an old
        monotonicity proof cannot authorize a newly reconstructed dataset, and applying a graduation
        transition here would bypass the proposal/owner-approval plane. The separate proposal tick
        may evaluate the enlarged cut through the existing record-only candidate path; this method
        never creates the proof or transition itself.
        """
        return self._fold_shadow_fills(reader, as_of=as_of, record_transitions=False)

    @staticmethod
    def _append_outcome_revision(
        connection: sqlite3.Connection,
        *,
        position_id: str,
        position_fills: Sequence[ShadowFillRecord],
        exits: Sequence[ShadowFillRecord],
        observed_at: datetime,
        available_at: datetime,
        net_r: float,
        cost_r: float,
    ) -> tuple[str, str, bool]:
        """Persist an immutable source/economics revision beside the compatibility projection."""
        source_ids = tuple(fill.event_id for fill in position_fills)
        source_json = json.dumps(source_ids, separators=(",", ":"))
        source_digest = hashlib.sha256(source_json.encode()).hexdigest()
        source_economics = tuple(
            (
                fill.event_id,
                fill.economics_digest
                or hashlib.sha256(
                    json.dumps(
                        (
                            fill.event_id,
                            fill.realized_pnl,
                            fill.fee_quote,
                            fill.allocated_entry_fee_quote,
                            fill.allocated_funding_quote,
                            fill.net_pnl,
                            fill.net_r,
                            fill.slippage_bps,
                            bool(fill.funding_complete),
                        ),
                        separators=(",", ":"),
                        allow_nan=False,
                    ).encode()
                ).hexdigest(),
                bool(fill.funding_complete),
            )
            for fill in position_fills
        )
        source_economics_json = json.dumps(
            source_economics, separators=(",", ":"), allow_nan=False
        )
        economics = {
            "gross_pnl_quote": sum(float(fill.realized_pnl) for fill in exits),
            "fee_quote": sum(
                float(fill.fee_quote) + float(fill.allocated_entry_fee_quote)
                for fill in exits
            ),
            "funding_quote": sum(float(fill.allocated_funding_quote) for fill in exits),
            "slippage_quote": sum(
                float(fill.quantity)
                * float(fill.price)
                * float(fill.slippage_bps or 0.0)
                / 10000.0
                for fill in exits
            ),
            "net_pnl_quote": sum(float(fill.net_pnl) for fill in exits if fill.net_pnl is not None),
            "net_r": float(net_r),
            "cost_r": float(cost_r),
        }
        economics_json = json.dumps(
            economics, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        economics_digest = hashlib.sha256(economics_json.encode()).hexdigest()
        revision_id = hashlib.sha256(
            json.dumps(
                {
                    "position_id": position_id,
                    "source_event_digest": source_digest,
                    "economics_digest": economics_digest,
                    "schema_version": 2,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        # ``available_at`` is the injected fold clock captured immediately before this source
        # transaction.  Using it as the write cut keeps deterministic replay while still preventing
        # a backdated fill event from claiming it was known at its old observed_at.
        written_at = available_at
        existing = connection.execute(
            "SELECT economics_digest FROM calibration_outcome_revisions_v2 WHERE revision_id = ?",
            (revision_id,),
        ).fetchone()
        if existing is not None:
            if existing["economics_digest"] != economics_digest:
                raise ValueError("calibration outcome revision conflict")
            return revision_id, economics_digest, False
        connection.execute(
            """
            INSERT INTO calibration_outcome_revisions_v2 (
                revision_id, position_id, source_event_ids, source_event_digest,
                source_economics_json,
                economics_json, economics_digest, observed_at, available_at, written_at,
                schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2)
            """,
            (
                revision_id,
                position_id,
                source_json,
                source_digest,
                source_economics_json,
                economics_json,
                economics_digest,
                _timestamp(observed_at),
                _timestamp(available_at),
                _timestamp(written_at),
            ),
        )
        return revision_id, economics_digest, True

    @staticmethod
    def _record_admission(
        connection: sqlite3.Connection,
        *,
        position_id: str,
        admitted: bool,
        reason: str,
        available_at: datetime,
    ) -> bool:
        """Append an availability-stamped admission change for an ALREADY-RECORDED row.

        Only a CHANGE is appended: the current admission at this cut is read first, and a repeat of
        the same verdict is a no-op, so a periodic fold neither grows the table nor creeps the
        stamp forward. Cuts before the stamp keep seeing what they always saw — the past row is
        never touched — while cuts at or after it get the corrected sample (astra A5 #4).
        """
        stamp = _timestamp(available_at)
        current = connection.execute(
            """
            SELECT admitted FROM calibration_admissions_v1
            WHERE position_id = ? AND available_at <= ? AND written_at <= ?
            ORDER BY available_at DESC, written_at DESC, admission_id DESC
            LIMIT 1
            """,
            (position_id, stamp, stamp),
        ).fetchone()
        # Absence means admitted, so a brand-new row needs no admission record at all.
        currently_admitted = True if current is None else bool(current["admitted"])
        if currently_admitted == bool(admitted):
            return False
        admission_id = hashlib.sha256(
            json.dumps(
                {
                    "admitted": bool(admitted),
                    "available_at": stamp,
                    "position_id": position_id,
                    "reason": reason,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO calibration_admissions_v1 (
                admission_id, position_id, admitted, reason, available_at, written_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (admission_id, position_id, int(admitted), reason, stamp, stamp),
        )
        return cursor.rowcount > 0

    @staticmethod
    def _append_observation_supplement(
        connection: sqlite3.Connection,
        *,
        position_id: str,
        existing: sqlite3.Row,
        risk_cash: float,
        episode_id: str | None,
        available_at: datetime,
    ) -> bool:
        """Append the grain facts this row still lacks, stamped with when they became knowable.

        Only BLANKS are supplemented: a value already on the row (or already supplied by an
        earlier supplement carrying the same content) is never revised, so the store keeps its
        write-once grain semantics while the PIT answer at every cut stays the answer that was true
        at that cut.

        ``supplement_id`` is the content hash, so re-folding the same knowledge is an exact no-op
        (``INSERT OR IGNORE``) rather than a fresh stamp that would creep the availability forward
        on every tick.
        """
        supplement_risk = (
            None if _row_optional(existing, "risk_cash") is not None else risk_cash
        )
        supplement_episode = (
            None if _row_optional(existing, "episode_id") is not None else episode_id
        )
        if supplement_risk is None and supplement_episode is None:
            return False
        supplement_id = hashlib.sha256(
            json.dumps(
                {
                    "episode_id": supplement_episode,
                    "position_id": position_id,
                    "risk_cash": supplement_risk,
                },
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
        stamp = _timestamp(available_at)
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO calibration_observation_supplements_v1 (
                supplement_id, position_id, episode_id, risk_cash, available_at, written_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                supplement_id,
                position_id,
                supplement_episode,
                supplement_risk,
                stamp,
                stamp,
            ),
        )
        return cursor.rowcount > 0

    @classmethod
    def _capture_eligible(cls, position_fills: Sequence[ShadowFillRecord]) -> bool:
        entries = tuple(
            fill for fill in position_fills if fill.action in (OrderAction.ENTRY, OrderAction.ADD)
        )
        exits = tuple(
            fill for fill in position_fills if fill.action in (OrderAction.REDUCE, OrderAction.PROTECT)
        )
        return bool(
            entries
            and exits
            and not any(fill.close_reason in _SYSTEM_CLOSE_REASONS for fill in exits)
            and quantity_reconciles(
                sum(fill.quantity for fill in exits), sum(fill.quantity for fill in entries)
            )
            and all(
                fill.net_r is not None
                and fill.net_pnl is not None
                and fill.funding_complete
                and math.isfinite(fill.initial_risk_cash)
                and fill.initial_risk_cash > 0
                for fill in exits
            )
            and cls._birth_attribution(list(position_fills)) is not None
        )

    def _fold_shadow_fills(
        self,
        reader: ShadowFillReader,
        *,
        as_of: datetime,
        record_transitions: bool,
    ) -> int:
        _aware(as_of, "as_of")
        fills = tuple(
            fill
            for fill in reader.read_shadow_fills(as_of=as_of)
            if fill.observed_at <= as_of
            and fill.available_at is not None
            and fill.available_at <= as_of
        )
        relation = self._campaign_relation(reader, as_of=as_of)
        episode_ids = relation.episode_by_position
        grouped: dict[str, list[ShadowFillRecord]] = {}
        for fill in fills:
            _aware(fill.observed_at, "fill observed_at")
            grouped.setdefault(fill.position_id, []).append(fill)
        for position_fills in grouped.values():
            position_fills.sort(key=lambda item: (item.observed_at, item.event_id))
        # CAMPAIGN-LEVEL ADMISSION (U2-1 #2 S0) — decided BEFORE anything is written or expected.
        # The sample unit is the whole campaign, so a campaign that is not yet complete-and-covered
        # contributes none of its legs; the capture coordinator must agree, or a held-back position
        # would leave a capture attempt open that this fold never reconciles.
        decisions = {
            position_id: self._fold_decision(position_id, position_fills)
            for position_id, position_fills in grouped.items()
        }
        blocked = self._campaign_blocked_positions(relation, decisions)
        excluded_system_closes = sum(
            1
            for decision in decisions.values()
            if decision.reason == "system_close"
        )
        capture_expectations: dict[str, CaptureExpectation] = {}
        if self._capture_coordinator is not None:
            for position_id, position_fills in grouped.items():
                if position_id in blocked or not self._capture_eligible(position_fills):
                    continue
                source_ids_json = json.dumps(
                    [fill.event_id for fill in position_fills], separators=(",", ":")
                )
                capture_expectations[position_id] = self._capture_coordinator.begin(
                    tick_id=f"calibration:{_timestamp(as_of)}",
                    plane=CapturePlane.OUTCOME,
                    source_store=self.capture_source_store,
                    scope_key=position_id,
                    expected=1,
                    expected_digest=hashlib.sha256(source_ids_json.encode()).hexdigest(),
                    opened_at=as_of,
                    settle_after=as_of,
                )

        inserted = 0
        touched_keys: set[CellKey] = set()
        capture_receipts: list[CaptureReceipt] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for position_id, position_fills in grouped.items():
                    decision = decisions[position_id]
                    admissible = (
                        decision.state == "foldable"
                        and decision.attribution is not None
                        and position_id not in blocked
                    )
                    if not admissible:
                        # ADMISSION HISTORY (astra A5 #4). Blocking only NEW records left a row
                        # recorded before its campaign broke sitting in CURRENT statistics as a
                        # one-parent campaign. An already-recorded row whose campaign is no longer
                        # a complete sample is withdrawn FROM THIS CUT ON — the past cut keeps its
                        # answer, which is what separates this from rewriting history. Only a
                        # campaign-scoped exclusion withdraws: a position that is merely not
                        # closed yet was never recorded in the first place.
                        if position_id in blocked and connection.execute(
                            "SELECT 1 FROM calibration_observations WHERE position_id = ?",
                            (position_id,),
                        ).fetchone():
                            self._record_admission(
                                connection,
                                position_id=position_id,
                                admitted=False,
                                reason="campaign_incomplete",
                                available_at=as_of,
                            )
                        continue
                    self._record_admission(
                        connection,
                        position_id=position_id,
                        admitted=True,
                        reason="campaign_complete",
                        available_at=as_of,
                    )
                    entries = tuple(
                        fill
                        for fill in position_fills
                        if fill.action in (OrderAction.ENTRY, OrderAction.ADD)
                    )
                    exits = tuple(
                        fill
                        for fill in position_fills
                        if fill.action in (OrderAction.REDUCE, OrderAction.PROTECT)
                    )
                    cell_key, correlation_cluster = decision.attribution
                    touched_keys.add(cell_key)
                    total_risk_cash = sum(fill.initial_risk_cash for fill in exits)
                    if any(
                        not math.isclose(
                            float(fill.net_r),
                            float(fill.net_pnl) / fill.initial_risk_cash,
                            rel_tol=1e-9,
                            abs_tol=1e-12,
                        )
                        for fill in exits
                        if fill.net_r is not None and fill.net_pnl is not None
                    ):
                        raise ValueError("shadow fill net-R identity conflict")
                    net_r = sum(
                        float(fill.net_pnl)
                        for fill in exits
                        if fill.net_pnl is not None
                    ) / total_risk_cash
                    cost_r = sum(
                        fill.fee_quote + fill.allocated_entry_fee_quote
                        for fill in exits
                    ) / total_risk_cash
                    opened_at = min(fill.observed_at for fill in entries)
                    observed_at = max(fill.observed_at for fill in exits)
                    event_ids = json.dumps(
                        [fill.event_id for fill in position_fills],
                        separators=(",", ":"),
                    )
                    values = (
                        position_id,
                        *self._key_values(cell_key),
                        net_r,
                        cost_r,
                        _timestamp(opened_at),
                        _timestamp(observed_at),
                        correlation_cluster,
                        event_ids,
                    )
                    existing = connection.execute(
                        "SELECT * FROM calibration_observations WHERE position_id = ?",
                        (position_id,),
                    ).fetchone()
                    episode_id = episode_ids.get(position_id)
                    if existing is None:
                        # ``available_at`` = fold 시각(이 지식이 store 에 들어온 순간) —
                        # backdated observed_at 과 독립인 PIT 가용시계(codex S0).
                        connection.execute(
                            """
                            INSERT INTO calibration_observations (
                                position_id, strategy_id, regime, side, style,
                                net_r, cost_r, opened_at, observed_at,
                                correlation_cluster, source_event_ids, available_at,
                                risk_cash, episode_id
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (*values, _timestamp(as_of), float(total_risk_cash), episode_id),
                        )
                        inserted += 1
                    else:
                        actual = (
                            existing["position_id"],
                            existing["strategy_id"],
                            existing["regime"],
                            existing["side"],
                            existing["style"],
                            float(existing["net_r"]),
                            float(existing["cost_r"]),
                            existing["opened_at"],
                            existing["observed_at"],
                            existing["correlation_cluster"],
                            existing["source_event_ids"],
                        )
                        if actual != values:
                            # A recorded observation is immutable ON THE SAME FACTS. Two different
                            # causes can make it differ, and conflating them bricked the whole lane
                            # (2026-07-21: one position grew 43 -> 49 events and EVERY calibration
                            # tick then raised, so cell statistics froze for 19h — silently, because
                            # the calibration worker is non-critical):
                            #   * APPEND-ONLY GROWTH — the stored source events are a strict prefix
                            #     subset of the current ones: the position took MORE exit fills after
                            #     a moment when its exits transiently reconciled (the ghost-position
                            #     class: the row outlived its own closure and 08 manage kept reducing
                            #     it). The CURRENT full lifecycle is the better truth, so re-record it
                            #     and WARN — the anomaly stays visible instead of freezing learning.
                            #   * DIVERGENCE — anything else (an event vanished, or a value changed
                            #     under a fixed event set) is real corruption of a point-in-time fact
                            #     and still fails closed, unchanged.
                            if self._is_append_only_growth(
                                existing["source_event_ids"], event_ids
                            ):
                                logger.warning(
                                    "calibration observation re-recorded for %s: source events "
                                    "grew after closure (%d -> %d) — a position kept filling past "
                                    "its own reconciliation; re-recording to the full lifecycle",
                                    position_id,
                                    len(json.loads(existing["source_event_ids"])),
                                    len(json.loads(event_ids)),
                                )
                                connection.execute(
                                    "DELETE FROM calibration_observations WHERE position_id = ?",
                                    (position_id,),
                                )
                                connection.execute(
                                    """
                                    INSERT INTO calibration_observations (
                                        position_id, strategy_id, regime, side, style,
                                        net_r, cost_r, opened_at, observed_at,
                                        correlation_cluster, source_event_ids, available_at,
                                        risk_cash, episode_id
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        *values,
                                        _timestamp(as_of),
                                        float(total_risk_cash),
                                        episode_id,
                                    ),
                                )
                            else:
                                raise ValueError("calibration observation conflict")
                        else:
                            # The row is proven identical on every immutable fact above, so the
                            # risk denominator recomputed here IS the one its stored ``net_r`` was
                            # divided by - supplying it is recovering a fact the pre-slice schema
                            # had no column for, not revising one. It is still KNOWLEDGE THAT
                            # ARRIVED NOW, so it is appended as an availability-stamped supplement
                            # instead of written back onto the row: an UPDATE kept the row's
                            # original ``available_at`` and therefore changed what every EARLIER
                            # cut answered (U2-1 #1 S0).
                            self._append_observation_supplement(
                                connection,
                                position_id=position_id,
                                existing=existing,
                                risk_cash=float(total_risk_cash),
                                episode_id=episode_id,
                                available_at=as_of,
                            )
                    revision_id, revision_digest, revision_written = self._append_outcome_revision(
                        connection,
                        position_id=position_id,
                        position_fills=position_fills,
                        exits=exits,
                        observed_at=observed_at,
                        available_at=as_of,
                        net_r=net_r,
                        cost_r=cost_r,
                    )
                    expectation = capture_expectations.get(position_id)
                    if expectation is not None:
                        receipt = CaptureReceipt(
                            attempt_id=expectation.attempt_id,
                            plane=CapturePlane.OUTCOME,
                            source_store=expectation.source_store,
                            # The expectation grain is one position outcome.  ``revision_id`` stays
                            # in source_digest/economics lineage; using it as source_key would make
                            # every valid receipt conflict with its position-scoped expectation.
                            source_key=position_id,
                            source_digest=revision_digest,
                            expectation_digest=expectation.expected_digest,
                            written=int(revision_written),
                            duplicate=int(not revision_written),
                            conflict=0,
                            error=0,
                            committed_at=as_of,
                            source_available_at=as_of,
                        )
                        record_capture_receipt(connection, receipt)
                        capture_receipts.append(receipt)
                if record_transitions:
                    for cell_key in touched_keys:
                        # ARMED-cell proof maintenance (졸업 루프 완결, 2026-08-05) — MUST run
                        # BEFORE the transition evaluation: folding a new observation makes the
                        # stored proof stale (data digest moved), and a stale proof turns
                        # ``eligible`` False, which would DEMOTE the approved-armed cell on its
                        # very next closed trade — an approve→trade→demote treadmill. Refreshing
                        # the mechanical proof on the SAME cut in the SAME transaction keeps an
                        # armed cell armed while its gates still pass, and lets the very same
                        # evaluation DEMOTE it the moment they fail (safety direction, automatic).
                        # PROMOTION STAYS APPROVAL-GATED: maintenance touches ONLY cells whose
                        # latest transition is ARMED_TIERED (an approval artifact), so no
                        # bootstrap/demoted cell can be armed by any automatic path.
                        self._maintain_armed_proof(connection, cell_key, as_of=as_of)
                        self._record_transition_if_eligible(
                            connection, cell_key, as_of=as_of
                        )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        self._seal_outcome_visibility()
        if self._capture_coordinator is not None:
            for receipt in capture_receipts:
                self._capture_coordinator.reconcile(receipt)
        if excluded_system_closes:
            logger.info(
                "calibration fold excluded %d system-closed position(s) (kill/venue) — "
                "policy exclusion, counted for cohort representativeness (quant D-①)",
                excluded_system_closes,
            )
        return inserted

    def _seal_outcome_visibility(self) -> None:
        visible_at = self._knowledge_clock()
        _aware(visible_at, "knowledge_clock")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT revision_id, available_at, written_at "
                "FROM calibration_outcome_revisions_v2 WHERE visible_at IS NULL"
            ).fetchall()
            for row in rows:
                row_visible = max(
                    visible_at,
                    datetime.fromisoformat(row["available_at"]),
                    datetime.fromisoformat(row["written_at"]),
                )
                connection.execute(
                    "UPDATE calibration_outcome_revisions_v2 SET visible_at = ? "
                    "WHERE revision_id = ?",
                    (_timestamp(row_visible), row["revision_id"]),
                )
            connection.execute("COMMIT")

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    def apply_graduation_approval(
        self,
        cell_key: CellKey,
        *,
        evidence_digest: str,
        observed_at: datetime,
        proposal_exists,
    ) -> str:
        """대표님 승인의 유일한 집행부 — 모든 게이트를 **서버에서 재계산**한다.

        클라이언트 payload 는 어떤 판정도 공급하지 못한다(grok S1): 단조성(walk-forward)·
        통계 게이트·data digest 전부를 현재 cut 의 관측으로 이 자리에서 다시 계산하고,
        호출자의 ``evidence_digest`` 는 그 재계산 결과와 **일치해야만** 한다. 제안 이후
        표본이 움직였으면 digest 가 어긋나 명시 거부된다.

        추가 hard gate 2종 (codex S1·S2):
        * ``proposal_exists(evidence_digest) -> bool`` — record-only 제안 원장에 이 digest
          의 제안이 실재해야 한다(주입식 port — calibration 은 proposals 평면을 import 하지
          않는 arch 경계 유지). 게이트가 전부 통과해도 **기록된 제안 없는 승인은 거부** —
          승인은 항상 큐에 뜬 제안에 대한 것이라는 UX 계약을 store 가 강제한다.
        * 최종 상태 검증 — 전이 평가 후 셀이 ARMED_TIERED 가 아니면(예: 강등과 동시각
          승인이라 재승격 시각 조건 미충족) 전체 ROLLBACK + 거부. "성공=ARMED, 실패=
          durable 부작용 0" 원자 계약.

        성공 시 proof 기록 + ARMED 전이를 한 트랜잭션으로 커밋하고 결과 상태를 반환한다.
        실패는 전부 ``ValueError``(사유 한국어) — durable 부작용 0."""
        _aware(observed_at, "observed_at")
        if not callable(proposal_exists):
            raise ValueError("proposal_exists port 가 필요합니다 (승인 원장 바인딩)")
        digest = evidence_digest.strip()
        if not digest:
            raise ValueError("evidence_digest 가 비었습니다")
        if not proposal_exists(digest):
            raise ValueError(
                "승인 대상 제안이 record-only 원장에 없습니다 — 큐에 뜬 제안만 승인 "
                "가능합니다"
            )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if not self._contract_is_bound(connection):
                    raise ValueError(_STALE_CONTRACT_ERROR)
                observations = self._observations(connection, cell_key, observed_at)
                monotonic = self._walk_forward_monotonic(connection, cell_key, observations)
                if not monotonic:
                    raise ValueError(
                        "현재 표본의 walk-forward 단조성 검증 실패 — 승인 불가"
                    )
                stats = self._statistics(observations)
                eligible = (
                    stats is not None
                    and stats.n_eff >= self._config.minimum_cell_n_eff
                    and stats.shrunk_net_r >= self._config.band_c_min
                    and stats.shrunk_lcb > 0
                )
                if not eligible:
                    raise ValueError("현재 표본이 통계 게이트 미달 — 승인 불가")
                data_digest = self._data_digest(observations)
                expected = self._proof_evidence_digest(
                    cell_key=cell_key,
                    data_digest=data_digest,
                    monotonicity_verified=True,
                    eligible=True,
                    proposed_state=GraduationState.ARMED_TIERED.value,
                )
                if digest != expected:
                    raise ValueError(
                        "제안 evidence 와 현재 표본이 불일치 — 제안 이후 표본이 "
                        "이동했거나 위조된 승인입니다. 다음 proof tick 재제안을 기다리십시오"
                    )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO calibration_monotonicity (
                        strategy_id, regime, side, style,
                        verified, data_as_of, data_digest, observed_at, evidence_digest,
                        code_digest
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        *self._key_values(cell_key),
                        1,
                        _timestamp(observed_at),
                        data_digest,
                        _timestamp(observed_at),
                        digest,
                        _CODE_DIGEST,
                    ),
                )
                self._record_transition_if_eligible(
                    connection, cell_key, as_of=observed_at
                )
                latest = self._latest_transition(
                    connection, cell_key, observed_at, inclusive=True
                )
                if (
                    latest is None
                    or latest["state"] != GraduationState.ARMED_TIERED.value
                ):
                    # 원자 계약(codex S2): 게이트·digest 가 다 맞아도 전이가 ARMED 로
                    # 끝나지 않으면(강등 동시각 승인 등) proof 만 남기지 않는다 — 전체
                    # 롤백 + 사유 있는 거부. 재시도는 다음 순간(observed_at 전진)에 성립.
                    raise ValueError(
                        "전이가 ARMED 로 커밋되지 않았습니다(강등과 동시각 승인 등) — "
                        "잠시 후 다시 승인하십시오"
                    )
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return latest["state"]

    def record_monotonicity_verification(
        self,
        cell_key: CellKey,
        *,
        verified: bool,
        data_as_of: datetime,
        observed_at: datetime,
        evidence_digest: str,
    ) -> None:
        """LOW-LEVEL proof recorder — ``verified`` 를 **검증 없이 신뢰**한다 (정직 표기).

        이 메서드 자체는 단조성을 재계산하지 않는다(grok S1 정정 — 종전 주석의 "게이트
        재검증" 주장은 통계·digest 축에만 참이었다). 따라서 **승인 경로는 절대 이걸 직접
        부르지 않는다** — 데스크 승인은 전 게이트를 서버 재계산하는
        :meth:`apply_graduation_approval` 단일 경로다. 이 recorder 는 신뢰 코드(테스트
        픽스처·오프라인 도구)의 원시 기록용으로만 남는다."""
        if not isinstance(verified, bool):
            raise TypeError("verified must be boolean")
        _aware(data_as_of, "data_as_of")
        _aware(observed_at, "observed_at")
        if data_as_of > observed_at:
            raise ValueError("monotonicity data_as_of cannot follow observed_at")
        digest = evidence_digest.strip()
        if not digest:
            raise ValueError("evidence_digest must be non-empty")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not self._contract_is_bound(connection):
                connection.execute("ROLLBACK")
                raise ValueError(_STALE_CONTRACT_ERROR)
            existing = connection.execute(
                """
                SELECT verified, data_as_of, evidence_digest
                FROM calibration_monotonicity
                WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
                  AND observed_at = ? AND code_digest = ?
                """,
                (*self._key_values(cell_key), _timestamp(observed_at), _CODE_DIGEST),
            ).fetchone()
            observations = self._observations(connection, cell_key, data_as_of)
            data_digest = self._data_digest(observations)
            values = (
                int(verified),
                _timestamp(data_as_of),
                digest,
            )
            if existing is not None:
                actual = (
                    int(existing["verified"]),
                    existing["data_as_of"],
                    existing["evidence_digest"],
                )
                if actual != values:
                    connection.execute("ROLLBACK")
                    raise ValueError("conflicting monotonicity proof timestamp")
                connection.execute("COMMIT")
                return
            connection.execute(
                """
                INSERT OR IGNORE INTO calibration_monotonicity (
                    strategy_id, regime, side, style,
                    verified, data_as_of, data_digest, observed_at, evidence_digest,
                    code_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    *self._key_values(cell_key),
                    int(verified),
                    _timestamp(data_as_of),
                    data_digest,
                    _timestamp(observed_at),
                    digest,
                    _CODE_DIGEST,
                ),
            )
            self._record_transition_if_eligible(
                connection, cell_key, as_of=observed_at
            )
            connection.execute("COMMIT")

    def _latest_monotonicity(
        self, connection: sqlite3.Connection, cell_key: CellKey, now: datetime
    ) -> sqlite3.Row | None:
        """The newest proof COMPUTED BY THIS CODE VERSION at or before ``now``.

        Evidence is namespaced by the code digest it was produced under (#10): a proof written by
        superseded graduation math attests to a different estimator, so it is kept (read-only,
        auditable) but never read as current. Rows predating the namespace column were stamped at
        open with the digest the store declared at that moment.
        """
        return connection.execute(
            """
            SELECT verified, data_as_of, data_digest, observed_at, evidence_digest, code_digest
            FROM calibration_monotonicity
            WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
              AND observed_at <= ? AND code_digest = ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (*self._key_values(cell_key), _timestamp(now), _CODE_DIGEST),
        ).fetchone()

    def _latest_transition(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        now: datetime,
        *,
        inclusive: bool,
    ) -> sqlite3.Row | None:
        operator = "<=" if inclusive else "<"
        # Same namespace rule as ``_latest_monotonicity``: a transition recorded under superseded
        # graduation math is history, not the cell's current state (#10).
        return connection.execute(
            f"""
            SELECT * FROM calibration_transitions
            WHERE strategy_id = ? AND regime = ? AND side = ? AND style = ?
              AND observed_at {operator} ? AND code_digest = ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (*self._key_values(cell_key), _timestamp(now), _CODE_DIGEST),
        ).fetchone()

    def _episodes(
        self, observations: tuple[sqlite3.Row, ...]
    ) -> tuple[_CellEpisode, ...]:
        """Fold observation ROWS into the campaign EPISODES a cell statistic samples (U2-1 S0).

        Grouping key = ``(episode_id or position_id, correlation_cluster)``. The cluster rides in
        the key deliberately: it is the dependence coordinate ``effective_sample_size`` consumes, so
        merging rows that disagree on it would manufacture one sample with no single cluster. Rows
        of one campaign that disagree therefore stay SEPARATE episodes rather than being collapsed
        under an arbitrarily chosen cluster.

        A multi-row episode is aggregated on CASH: ``net_r = SUM(net_r_i * risk_i) / SUM(risk_i)``
        (identically ``SUM(net cash) / SUM(risk cash)``, since each row's ratio was divided by
        exactly that row's ``risk_cash``), and ``cost_r`` the same way on the fee numerator. That is
        the split-invariance: re-legging the same cash into more rows cannot move the value. When
        any member lacks a usable ``risk_cash`` the weights are unknown, so the episode is NOT
        merged - its rows stay singletons (the pre-slice grain) and the degradation is logged once
        per episode rather than being averaged over silently.
        """
        grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
        attributed: set[tuple[str, str]] = set()
        for row in observations:
            episode_id = _row_optional(row, "episode_id")
            key = (
                str(episode_id) if episode_id else str(row["position_id"]),
                str(row["correlation_cluster"]),
            )
            if episode_id:
                attributed.add(key)
            grouped.setdefault(key, []).append(row)
        episodes: list[_CellEpisode] = []
        for key, rows in grouped.items():
            episode_id, cluster = key
            episodes.extend(
                self._fold_episode(
                    episode_id, cluster, rows, attributed=key in attributed
                )
            )
        return tuple(
            sorted(
                episodes,
                key=lambda episode: (
                    episode.available_at,
                    episode.observed_at,
                    episode.episode_id,
                ),
            )
        )

    def _fold_episode(
        self,
        episode_id: str,
        cluster: str,
        rows: list[sqlite3.Row],
        *,
        attributed: bool,
    ) -> tuple[_CellEpisode, ...]:
        """``attributed`` = these rows carry a recorded campaign relation at the reading cut.

        It is the ONLY source of the ``campaign`` grain label: a single-parent campaign is a
        campaign (one row, same number either way), while a degraded merge is NOT — if the members
        could not be re-summed on cash, the aggregation did not happen and the label must say
        ``position`` rather than advertise an invariance the value does not have.
        """

        def singleton(row: sqlite3.Row, grain: str) -> _CellEpisode:
            return _CellEpisode(
                episode_id=str(row["position_id"]),
                position_ids=(str(row["position_id"]),),
                net_r=float(row["net_r"]),
                cost_r=float(row["cost_r"]),
                opened_at=row["opened_at"],
                observed_at=row["observed_at"],
                available_at=_row_availability(row),
                correlation_cluster=str(row["correlation_cluster"]),
                grain=grain,
            )

        if len(rows) == 1:
            return (
                singleton(
                    rows[0], GRAIN_CAMPAIGN if attributed else GRAIN_POSITION
                ),
            )
        risks = [_row_optional(row, "risk_cash") for row in rows]
        if any(
            value is None
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) <= 0.0
            for value in risks
        ):
            if episode_id not in self._reported_episode_degradations:
                self._reported_episode_degradations.add(episode_id)
                logger.warning(
                    "calibration episode %s spans %d positions but lacks per-row risk_cash - "
                    "folded as separate position episodes (pre-campaign grain)",
                    episode_id,
                    len(rows),
                )
            return tuple(singleton(row, GRAIN_POSITION) for row in rows)
        weights = [float(value) for value in risks]
        total_risk = math.fsum(weights)
        net_r = (
            math.fsum(
                float(row["net_r"]) * weight for row, weight in zip(rows, weights)
            )
            / total_risk
        )
        cost_r = (
            math.fsum(
                float(row["cost_r"]) * weight for row, weight in zip(rows, weights)
            )
            / total_risk
        )
        return (
            _CellEpisode(
                episode_id=episode_id,
                position_ids=tuple(sorted(str(row["position_id"]) for row in rows)),
                net_r=net_r,
                cost_r=cost_r,
                opened_at=min(row["opened_at"] for row in rows),
                observed_at=max(row["observed_at"] for row in rows),
                available_at=max(_row_availability(row) for row in rows),
                correlation_cluster=cluster,
                grain=GRAIN_CAMPAIGN if attributed else GRAIN_POSITION,
            ),
        )

    @staticmethod
    def _sample_grain(episodes: tuple[_CellEpisode, ...]) -> str:
        """The cell's honest grain label — ``mixed`` when it samples both units at once.

        A cell holding both campaign episodes and un-attributed position episodes is NOT
        split-invariant (re-legging one of the un-attributed rows would still move the mean), so it
        must not be published as ``campaign``.
        """
        grains = {episode.grain for episode in episodes}
        if not grains:
            return GRAIN_EMPTY
        if len(grains) == 1:
            return next(iter(grains))
        return GRAIN_MIXED

    @staticmethod
    def _effective_observations(
        episodes: tuple[_CellEpisode, ...],
    ) -> tuple[EffectiveObservation, ...]:
        return tuple(
            EffectiveObservation(
                position_id=episode.episode_id,
                net_r=episode.net_r,
                opened_at=datetime.fromisoformat(episode.opened_at),
                closed_at=datetime.fromisoformat(episode.observed_at),
                correlation_cluster=episode.correlation_cluster,
            )
            for episode in episodes
        )

    def _effective_n(self, observations: tuple[sqlite3.Row, ...]) -> float:
        return effective_sample_size(
            self._effective_observations(self._episodes(observations))
        )

    def _data_digest(self, observations: tuple[sqlite3.Row, ...]) -> str:
        by_position = {str(row["position_id"]): row for row in observations}
        payload = [
            {
                "closed_at": episode.observed_at,
                "cluster": episode.correlation_cluster,
                "cost_r": episode.cost_r,
                "episode_id": episode.episode_id,
                # The grain is part of WHAT this sample is, so a proof binds to it: the same rows
                # read before and after a campaign relation became visible are different samples.
                "grain": episode.grain,
                "net_r": episode.net_r,
                "opened_at": episode.opened_at,
                "position_ids": list(episode.position_ids),
                "source_event_ids": [
                    json.loads(by_position[position_id]["source_event_ids"])
                    for position_id in episode.position_ids
                ],
            }
            for episode in self._episodes(observations)
        ]
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _statistics(
        self,
        observations: tuple[sqlite3.Row, ...],
        *,
        since: datetime | None = None,
    ) -> _CalibrationStats | None:
        """Shrunk cell statistics over a point-in-time observation set.

        COST-REGIME BREAK: a cell keeps every observation it ever recorded and there is no rolling
        window, so observations priced under different cost models are averaged into ONE mean
        forever — an older, cheaper cohort flatters ``mean_cost_r`` (and therefore ``raw_net_r``)
        indefinitely. Each row carries its own ``cost_r``, so the regimes ARE separable: ``since``
        restricts the fold to ``observed_at >= since`` and makes a single cost regime interrogable.
        It defaults to ``None`` (= every observation), which is exactly the live graduation/lookup
        cut; nothing on the live path passes it. Segmenting production statistics — i.e. deciding
        that pre-break samples must stop counting toward an arm — is a separate judgement.
        """
        if since is not None:
            _aware(since, "since")
            cutoff = _timestamp(since)
            observations = tuple(
                row for row in observations if row["observed_at"] >= cutoff
            )
        # SAMPLE UNIT = EPISODE (U2-1 S0). Everything below - mean, variance, the LCB it feeds,
        # the cost tail and n_eff - is computed over campaign episodes, never over raw position
        # rows, so re-legging one campaign into more positions cannot move a single statistic.
        episodes = self._episodes(observations)
        n_eff = effective_sample_size(self._effective_observations(episodes))
        if n_eff <= 0:
            return None
        net_values = [episode.net_r for episode in episodes]
        cost_values = [episode.cost_r for episode in episodes]
        raw_net_r = sum(net_values) / len(net_values)
        mean_cost_r = sum(cost_values) / len(cost_values)
        cost_r_tail = max(
            mean_cost_r, _upper_order_statistic(cost_values, _COST_TAIL_QUANTILE)
        )
        # KNOWN LIMITATION (audit 2026-09-05, not fixed here): with a single observation there is
        # no dispersion estimate, so ``raw_lcb`` below falls back to the point estimate — a bound
        # equal to the mean is not a bound. It is UNREACHABLE on the arming path (the live
        # ``minimum_cell_n_eff`` floor is 100, and ``lookup``/graduation refuse anything under it),
        # so today it only colours diagnostics and walk-forward prefixes, which is why the honest
        # fix (refusing statistics under n < 2) is a separate slice: several store tests
        # deliberately arm from ONE observation under a test-only floor of 1.0.
        if len(net_values) > 1:
            variance = sum((value - raw_net_r) ** 2 for value in net_values) / (
                len(net_values) - 1
            )
            # z=1.645 = one-sided 95% lower confidence bound (measurement
            # dial — conservative direction; SE uses n_eff <= len, inflating
            # the bound further).
            raw_lcb = raw_net_r - 1.645 * math.sqrt(variance / n_eff)
        else:
            raw_lcb = raw_net_r
        credibility = n_eff / (n_eff + self._config.shrinkage_k)
        shrunk_net_r = self._config.prior_net_r + (
            raw_net_r - self._config.prior_net_r
        ) * credibility
        shrunk_lcb = self._config.prior_net_r + (
            raw_lcb - self._config.prior_net_r
        ) * credibility
        return _CalibrationStats(
            n_eff=n_eff,
            raw_net_r=raw_net_r,
            mean_cost_r=mean_cost_r,
            cost_r_tail=cost_r_tail,
            shrunk_net_r=shrunk_net_r,
            shrunk_lcb=shrunk_lcb,
            grain=self._sample_grain(episodes),
            episode_count=len(episodes),
        )

    def _maintain_armed_proof(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        *,
        as_of: datetime,
    ) -> None:
        """Re-record the mechanical monotonicity proof for a CURRENTLY-ARMED cell on the
        current cut (same transaction as the fold that moved the cut).

        Arming is an approval artifact (대표님 버튼 → ``record_monotonicity_verification``);
        this maintenance can never CREATE that state — a cell whose latest transition is not
        ARMED_TIERED returns immediately, so bootstrap/demoted cells stay un-armable by any
        automatic path (record-only red line 보존). What it CAN do is keep an approved arm
        honest: fresh proof + passing gates → the transition evaluation right after leaves
        the cell armed; fresh proof + failing gates → it auto-DEMOTES (conservative
        direction, no approval needed to reduce risk). Re-arming after a demotion requires
        a NEW approval (the proposal lane re-proposes when gates recover)."""
        latest = self._latest_transition(connection, cell_key, as_of, inclusive=True)
        if latest is None or latest["state"] != GraduationState.ARMED_TIERED.value:
            return
        observations = self._observations(connection, cell_key, as_of)
        data_digest = self._data_digest(observations)
        prior = self._latest_monotonicity(connection, cell_key, as_of)
        if prior is not None and prior["data_digest"] == data_digest:
            return  # proof already covers this exact cut — nothing to maintain
        monotonic = self._walk_forward_monotonic(connection, cell_key, observations)
        stats = self._statistics(observations)
        eligible = (
            monotonic
            and stats is not None
            and stats.n_eff >= self._config.minimum_cell_n_eff
            and stats.shrunk_net_r >= self._config.band_c_min
            and stats.shrunk_lcb > 0
        )
        evidence_digest = self._proof_evidence_digest(
            cell_key=cell_key,
            data_digest=data_digest,
            monotonicity_verified=monotonic,
            eligible=eligible,
            proposed_state=(
                GraduationState.ARMED_TIERED.value
                if eligible
                else GraduationState.DEMOTED.value
            ),
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO calibration_monotonicity (
                strategy_id, regime, side, style,
                verified, data_as_of, data_digest, observed_at, evidence_digest,
                code_digest
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                *self._key_values(cell_key),
                int(monotonic),
                _timestamp(as_of),
                data_digest,
                _timestamp(as_of),
                evidence_digest,
                _CODE_DIGEST,
            ),
        )

    def _record_transition_if_eligible(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        *,
        as_of: datetime,
    ) -> None:
        proof = self._latest_monotonicity(connection, cell_key, as_of)
        if proof is None:
            return
        observations = self._observations(connection, cell_key, as_of)
        stats = self._statistics(observations)
        latest = self._latest_transition(
            connection, cell_key, as_of, inclusive=True
        )
        proof_cut_is_current = (
            not observations
            or max(_row_availability(row) for row in observations)
            <= proof["data_as_of"]
        )
        data_digest = self._data_digest(observations)
        eligible = (
            bool(proof["verified"])
            and proof_cut_is_current
            and data_digest == proof["data_digest"]
            and stats is not None
            and stats.n_eff >= self._config.minimum_cell_n_eff
            and stats.shrunk_net_r >= self._config.band_c_min
            and stats.shrunk_lcb > 0
        )
        target: str | None = None
        if eligible and (
            latest is None
            or latest["state"] != GraduationState.DEMOTED.value
            or proof["observed_at"] > latest["observed_at"]
        ):
            target = GraduationState.ARMED_TIERED.value
        elif (
            latest is not None
            and latest["state"] == GraduationState.ARMED_TIERED.value
            and not eligible
        ):
            target = GraduationState.DEMOTED.value
        # ARMED re-affirmation on a moved cut (졸업 루프 완결 2026-08-05): ``lookup`` 의
        # ``authoritative_arm`` 은 전이 row 의 data_digest 가 현재 표본 digest 와 일치할
        # 때만 arm 을 인정한다 — 상태가 같다고 append 를 생략하면 유지 proof 가 갱신돼도
        # 전이 digest 가 낡아 armed 셀이 즉시 bootstrap 으로 떨어진다. 같은 상태라도
        # digest 가 움직였으면 새 ARMED row 를 append 한다(승격 아님 — 이미 승인된 상태의
        # 재확인이며, fold 당 최대 1 row 로 유계·append-only 원장 의미론 그대로).
        reaffirm = (
            target == GraduationState.ARMED_TIERED.value
            and latest is not None
            and latest["state"] == target
            and latest["data_digest"] != data_digest
        )
        if target is None or (
            latest is not None and latest["state"] == target and not reaffirm
        ):
            return
        if not self._contract_is_bound(connection):
            raise ValueError(_STALE_CONTRACT_ERROR)
        connection.execute(
            """
            INSERT INTO calibration_transitions (
                strategy_id, regime, side, style,
                state, observed_at, evidence_digest,
                code_digest, data_digest, config_digest
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                *self._key_values(cell_key),
                target,
                _timestamp(as_of),
                proof["evidence_digest"],
                _CODE_DIGEST,
                data_digest,
                self._config_digest,
            ),
        )

    # -- record-only graduation proof runner (writes NOTHING to this store) ---

    def evaluate_graduation_candidates(
        self, *, as_of: datetime
    ) -> tuple[GraduationCandidate, ...]:
        """Compute the graduation proof + statistical gates for every cell — READ-ONLY.

        This is the missing PROOF RUNNER, in a record-only form. It NEVER writes the calibration
        store: no ``calibration_monotonicity`` row, no ``calibration_transitions`` row. Writing a
        monotonicity row would be UNSAFE here — the very next ``refresh_from_shadow_fills`` calls
        ``_record_transition_if_eligible`` for every touched cell, which reads the latest monotonicity
        proof and WOULD commit an ARMED transition, silently applying the promotion. So the proof is
        computed purely in memory and returned; a downstream record-only sink (the proposals store)
        persists it, and the live ``lookup`` stays byte-identical (still ungraduated → bootstrap edge).

        Point-in-time: only observations with ``observed_at <= as_of`` are considered (the SAME cut
        the live pipeline uses), so a proof can never read an outcome that had not closed by ``as_of``.

        Returns one candidate per cell whose proposed graduation state DIFFERS from its current state
        (an actionable proposal); cells with no state change yield nothing.
        """
        _aware(as_of, "as_of")
        candidates: list[GraduationCandidate] = []
        with self._connect() as connection:
            for cell_key in self._distinct_cells(connection, as_of):
                observations = self._observations(connection, cell_key, as_of)
                latest = self._latest_transition(
                    connection, cell_key, as_of, inclusive=True
                )
                candidate = self._evaluate_candidate(
                    connection, cell_key, observations, latest, as_of
                )
                if candidate is not None:
                    candidates.append(candidate)
        return tuple(candidates)

    def _distinct_cells(
        self, connection: sqlite3.Connection, as_of: datetime
    ) -> tuple[CellKey, ...]:
        rows = connection.execute(
            """
            SELECT DISTINCT strategy_id, regime, side, style
            FROM calibration_observations
            WHERE observed_at <= ?
            ORDER BY strategy_id, regime, side, style
            """,
            (_timestamp(as_of),),
        ).fetchall()
        return tuple(
            CellKey(row["strategy_id"], row["regime"], Side(row["side"]), row["style"])
            for row in rows
        )

    def _evaluate_candidate(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        observations: tuple[sqlite3.Row, ...],
        latest: sqlite3.Row | None,
        as_of: datetime,
    ) -> Optional[GraduationCandidate]:
        stats = self._statistics(observations)
        data_digest = self._data_digest(observations)
        monotonic = self._walk_forward_monotonic(connection, cell_key, observations)
        cut = _timestamp(as_of)
        # By construction ``as_of`` is >= every observation's availability (they were filtered
        # ``<= as_of``), so the cut is current; kept as an explicit gate for parity with the machine.
        proof_cut_is_current = not observations or (
            max(_row_availability(row) for row in observations) <= cut
        )
        gate_failures: list[str] = []
        if stats is None:
            gate_failures.append("no_statistics")
        else:
            if stats.n_eff < self._config.minimum_cell_n_eff:
                gate_failures.append("n_eff_below_floor")
            if stats.shrunk_net_r < self._config.band_c_min:
                gate_failures.append("shrunk_net_r_below_band_c")
            if stats.shrunk_lcb <= 0:
                gate_failures.append("shrunk_lcb_not_positive")
        if not monotonic:
            gate_failures.append("monotonicity_unverified")
        if not proof_cut_is_current:
            gate_failures.append("proof_cut_stale")
        eligible = not gate_failures

        current_state = (
            latest["state"] if latest is not None else GraduationState.BOOTSTRAP.value
        )
        proposed_state = self._proposed_transition(eligible, latest, as_of)
        if proposed_state is None or proposed_state == current_state:
            return None

        n_eff = stats.n_eff if stats is not None else 0.0
        raw_net_r = stats.raw_net_r if stats is not None else 0.0
        shrunk_net_r = stats.shrunk_net_r if stats is not None else 0.0
        shrunk_lcb = stats.shrunk_lcb if stats is not None else 0.0
        mean_cost_r = stats.mean_cost_r if stats is not None else 0.0
        band = self._band(shrunk_net_r) if stats is not None else None
        evidence_digest = self._proof_evidence_digest(
            cell_key=cell_key,
            data_digest=data_digest,
            monotonicity_verified=monotonic,
            eligible=eligible,
            proposed_state=proposed_state,
        )
        return GraduationCandidate(
            strategy_id=cell_key.strategy_id,
            regime=cell_key.regime,
            side=cell_key.side,
            style=cell_key.style,
            as_of=as_of,
            current_state=current_state,
            proposed_state=proposed_state,
            eligible=eligible,
            monotonicity_verified=monotonic,
            proof_cut_is_current=proof_cut_is_current,
            n_eff=n_eff,
            observation_count=len(observations),
            raw_net_r=raw_net_r,
            shrunk_net_r=shrunk_net_r,
            shrunk_lcb=shrunk_lcb,
            mean_cost_r=mean_cost_r,
            band=band,
            data_digest=data_digest,
            code_digest=_CODE_DIGEST,
            config_digest=self._config_digest,
            proof_version=_MONOTONICITY_PROOF_VERSION,
            gate_failures=tuple(gate_failures),
            evidence_digest=evidence_digest,
            grain=(
                self._sample_grain(self._episodes(observations))
                if stats is None
                else stats.grain
            ),
            episode_count=(
                len(self._episodes(observations))
                if stats is None
                else stats.episode_count
            ),
        )

    def _proposed_transition(
        self,
        eligible: bool,
        latest: sqlite3.Row | None,
        as_of: datetime,
    ) -> Optional[str]:
        """The target state the graduation machine WOULD commit — mirrors ``_record_transition_if_eligible``.

        Kept byte-for-byte parallel to the live machine so a proposal predicts exactly what applying
        the proof later would do (an ARM when eligible, a DEMOTE when an armed cell loses eligibility),
        with the same DEMOTED-rearm guard keyed on the proof's ``observed_at`` (= ``as_of`` here).
        """
        latest_state = latest["state"] if latest is not None else None
        cut = _timestamp(as_of)
        target: str | None = None
        if eligible and (
            latest is None
            or latest_state != GraduationState.DEMOTED.value
            or cut > latest["observed_at"]
        ):
            target = GraduationState.ARMED_TIERED.value
        elif (
            latest is not None
            and latest_state == GraduationState.ARMED_TIERED.value
            and not eligible
        ):
            target = GraduationState.DEMOTED.value
        if target is None or (latest is not None and latest_state == target):
            return None
        return target

    def _walk_forward_monotonic(
        self,
        connection: sqlite3.Connection,
        cell_key: CellKey,
        observations: tuple[sqlite3.Row, ...],
    ) -> bool:
        """Point-in-time walk-forward monotonicity proof (parameter-free — reuses the config dials).

        The stored ``verified`` bool never had an in-code producer; this is a conservative, defensible
        first definition. Walking the observations forward by their availability (``observed_at``), the
        proof holds iff at EVERY point-in-time cut where the cell had already met the sample floor
        (``n_eff >= minimum_cell_n_eff``), the shrunk net-R stayed at/above the band-C floor with a positive
        shrunk LCB — i.e. the edge, once it had enough samples, was SUSTAINED and never an edge that
        appeared then vanished. Requires at least one qualifying cut (else the cell has no proven edge
        history → unverified, fail-closed).

        Every cut reuses ``_statistics`` (the SAME shrinkage/LCB math the live ``lookup`` uses), so the
        proof cannot diverge from the production edge computation. Each prefix uses only observations up
        to that cut, so no future outcome informs an earlier cut (no lookahead inside the walk-forward).
        """
        if not observations:
            return False
        # cut 축 = 가용(지식) 시각 (codex S0): backdated observed_at 으로 걷으면 나중에
        # 알려진 결과가 이른 cut 의 prefix 에 편입돼 "그때도 유지됐던 엣지" 주장이 미래
        # 정보를 본다. 레거시 row 는 available_at=observed_at 백필이라 종전과 동일 경로.
        cut_points = sorted({_row_availability(row) for row in observations})
        qualified = False
        for cut in cut_points:
            # EACH PREFIX IS ITS OWN PIT QUESTION (astra A5 #2, S0). Slicing the rows this method
            # was HANDED reuses the OUTER cut's supplement resolution, so a campaign relation
            # learned at T2 silently joined the T1 prefix and "sustained since T1" became provable
            # from evidence that did not exist then (reproduced at the live floor: 100 pairs went
            # raw 0.0/unproven to raw 0.8/proven purely by adding the relation afterwards).
            # Re-reading through ``_observations`` is what makes each cut see only the relation
            # that was visible AT it — and it is the SAME reader the live path uses, so the two
            # can never diverge.
            prefix = self._observations(
                connection, cell_key, datetime.fromisoformat(cut)
            )
            stats = self._statistics(prefix)
            if stats is None or stats.n_eff < self._config.minimum_cell_n_eff:
                continue
            qualified = True
            if (
                stats.shrunk_net_r < self._config.band_c_min
                or stats.shrunk_lcb <= 0
            ):
                return False
        return qualified

    @staticmethod
    def _proof_evidence_digest(
        *,
        cell_key: CellKey,
        data_digest: str,
        monotonicity_verified: bool,
        eligible: bool,
        proposed_state: str,
    ) -> str:
        payload = {
            "cell": [
                cell_key.strategy_id,
                cell_key.regime,
                cell_key.side.value,
                cell_key.style,
            ],
            "code_digest": _CODE_DIGEST,
            "data_digest": data_digest,
            "eligible": eligible,
            "monotonicity_verified": monotonicity_verified,
            "proof_version": _MONOTONICITY_PROOF_VERSION,
            "proposed_state": proposed_state,
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _observations(
        self, connection: sqlite3.Connection, cell_key: CellKey, now: datetime
    ) -> tuple[sqlite3.Row, ...]:
        """cut ``now`` 에서 **알려져 있던** 관측만 — 이벤트·가용 두 시계 모두 ≤ cut.

        ``observed_at``(이벤트 시각)만 필터하면 gap back-fill 이 소급 스탬프한 체결이
        "그때 이미 알았던 것"처럼 과거 cut 에 편입된다(codex S0 — 학습 lookahead).
        정렬도 가용 시각 우선: walk-forward 는 지식이 도착한 순서로 걷는 증명이다.

        SUPPLEMENTS ARE PART OF THE CUT (U2-1 #1 S0). ``risk_cash``/``episode_id`` may have been
        learned after the row was written, and each such supplement carries its own
        ``available_at``; only the latest one visible at this cut is applied. The ROW's own value
        always wins when it has one (a recorded grain is write-once — a supplement fills a blank,
        it never revises a recorded fact), which is what makes a past query byte-identical before
        and after a later backfill.

        SO IS ADMISSION (astra A5 #4). A relation can change AFTER a row was recorded — a sibling
        opens, or a second campaign claims the parent — and the row then stops being a valid
        sample even though it was one when it was written. Deleting it would rewrite the past;
        leaving it would keep a now-incomplete campaign in current statistics. Instead each change
        appends an availability-stamped admission, and the latest one visible at THIS cut decides:
        cuts before it still see the row, cuts at or after it do not. Absence means admitted, so
        every pre-existing row is unaffected.
        """
        cut = _timestamp(now)
        strategy_id, regime, side, style = self._key_values(cell_key)
        return tuple(
            connection.execute(
                """
                SELECT o.position_id, o.strategy_id, o.regime, o.side, o.style,
                       o.net_r, o.cost_r, o.opened_at, o.observed_at,
                       o.correlation_cluster, o.source_event_ids, o.available_at,
                       COALESCE(o.risk_cash, (
                           SELECT s.risk_cash
                           FROM calibration_observation_supplements_v1 s
                           WHERE s.position_id = o.position_id
                             AND s.risk_cash IS NOT NULL
                             AND s.available_at <= :cut AND s.written_at <= :cut
                           ORDER BY s.available_at DESC, s.written_at DESC,
                                    s.supplement_id DESC
                           LIMIT 1
                       )) AS risk_cash,
                       COALESCE(o.episode_id, (
                           SELECT s.episode_id
                           FROM calibration_observation_supplements_v1 s
                           WHERE s.position_id = o.position_id
                             AND s.episode_id IS NOT NULL
                             AND s.available_at <= :cut AND s.written_at <= :cut
                           ORDER BY s.available_at DESC, s.written_at DESC,
                                    s.supplement_id DESC
                           LIMIT 1
                       )) AS episode_id
                FROM calibration_observations o
                WHERE o.strategy_id = :strategy_id AND o.regime = :regime
                  AND o.side = :side AND o.style = :style
                  AND o.observed_at <= :cut
                  AND COALESCE(o.available_at, o.observed_at) <= :cut
                  AND COALESCE((
                      SELECT a.admitted
                      FROM calibration_admissions_v1 a
                      WHERE a.position_id = o.position_id
                        AND a.available_at <= :cut AND a.written_at <= :cut
                      ORDER BY a.available_at DESC, a.written_at DESC, a.admission_id DESC
                      LIMIT 1
                  ), 1) = 1
                ORDER BY COALESCE(o.available_at, o.observed_at), o.observed_at,
                         o.position_id
                """,
                {
                    "cut": cut,
                    "strategy_id": strategy_id,
                    "regime": regime,
                    "side": side,
                    "style": style,
                },
            ).fetchall()
        )

    def position_outcomes(self, *, as_of: datetime) -> tuple[CalibrationOutcomeRefV1, ...]:
        """PIT identity/source-fill references; economic values stay in this store."""
        _aware(as_of, "as_of")
        self._seal_outcome_visibility()
        cut = _timestamp(as_of)
        with self._connect() as connection:
            revision_rows = connection.execute(
                """
                SELECT position_id, source_event_ids, source_economics_json,
                       available_at AS knowledge_at
                FROM (
                    SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY position_id
                        ORDER BY available_at DESC, written_at DESC, revision_id DESC
                    ) AS revision_rank
                    FROM calibration_outcome_revisions_v2
                    WHERE observed_at <= ? AND available_at <= ? AND written_at <= ?
                      AND visible_at IS NOT NULL AND visible_at <= ?
                )
                WHERE revision_rank = 1
                """,
                (cut, cut, cut, cut),
            ).fetchall()
            revised_ids = tuple(
                row["position_id"]
                for row in connection.execute(
                    "SELECT DISTINCT position_id FROM calibration_outcome_revisions_v2"
                ).fetchall()
            )
            legacy_query = (
                """
                SELECT position_id, source_event_ids, NULL AS source_economics_json,
                       COALESCE(available_at, observed_at) AS knowledge_at
                FROM calibration_observations
                WHERE observed_at <= ? AND COALESCE(available_at, observed_at) <= ?
                """,
            )
            legacy_sql = legacy_query[0]
            params: tuple[object, ...] = (cut, cut)
            if revised_ids:
                legacy_sql += " AND position_id NOT IN (" + ",".join("?" for _ in revised_ids) + ")"
                params += revised_ids
            legacy_rows = connection.execute(legacy_sql, params).fetchall()
        rows = sorted(
            (*revision_rows, *legacy_rows),
            key=lambda row: (row["knowledge_at"], row["position_id"]),
        )
        return tuple(
            CalibrationOutcomeRefV1(
                position_id=row["position_id"],
                source_event_ids=tuple(json.loads(row["source_event_ids"])),
                available_at=datetime.fromisoformat(row["knowledge_at"]),
                source_economics_refs=(
                    ()
                    if row["source_economics_json"] is None
                    else tuple(tuple(item) for item in json.loads(row["source_economics_json"]))
                ),
            )
            for row in rows
        )

    def position_outcome_ids(self, *, as_of: datetime) -> tuple[str, ...]:
        """Backward-compatible identity projection for existing diagnostics."""
        return tuple(item.position_id for item in self.position_outcomes(as_of=as_of))

    def _band(self, shrunk_net_r: float) -> str | None:
        if shrunk_net_r >= self._config.band_a_min:
            return "A"
        if shrunk_net_r >= self._config.band_b_min:
            return "B"
        if shrunk_net_r >= self._config.band_c_min:
            return "C"
        return None

    def lookup(
        self,
        cell_key: CellKey,
        now: datetime,
        *,
        scenario_id: str,
        liquidity_state: str,
        expires_at: datetime,
        capacity_notional: float,
    ) -> EdgeEstimate:
        _aware(now, "now")
        _aware(expires_at, "expires_at")
        if expires_at <= now:
            raise ValueError("expires_at must be after now")
        if not math.isfinite(capacity_notional) or capacity_notional < 0:
            raise ValueError("capacity_notional must be finite and non-negative")
        with self._connect() as connection:
            observations = self._observations(connection, cell_key, now)
            transition = self._latest_transition(
                connection, cell_key, now, inclusive=False
            )
        stats = self._statistics(observations)
        current_data_digest = self._data_digest(observations)
        authoritative_arm = (
            transition is not None
            and transition["state"] == GraduationState.ARMED_TIERED.value
            and transition["code_digest"] == _CODE_DIGEST
            and transition["config_digest"] == self._config_digest
            and transition["data_digest"] == current_data_digest
        )
        if (
            stats is None
            or stats.n_eff < self._config.minimum_cell_n_eff
            or not authoritative_arm
            or self._band(stats.shrunk_net_r) is None
            or stats.shrunk_lcb <= 0
        ):
            return resolve_edge_estimate(
                None,
                strategy_id=cell_key.strategy_id,
                scenario_id=scenario_id,
                regime=cell_key.regime,
                side=cell_key.side,
                style=cell_key.style,
                liquidity_state=liquidity_state,
                calibrated_at=now,
                expires_at=expires_at,
            )
        provenance = (
            "shadow-fill-net-r:complete-position",
            f"cell:{cell_key.strategy_id}:{cell_key.regime}:{cell_key.side.value}:{cell_key.style}",
            f"as_of:{_timestamp(now)}",
            f"transition:{transition['observed_at']}:{transition['data_digest']}",
            (
                f"dials:k={self._config.shrinkage_k}:"
                f"n={self._config.minimum_cell_n_eff}:"
                f"cuts={self._config.band_a_min},{self._config.band_b_min},"
                f"{self._config.band_c_min}"
            ),
        )
        return EdgeEstimate(
            strategy_id=cell_key.strategy_id,
            scenario_id=scenario_id,
            regime=cell_key.regime,
            side=cell_key.side,
            style=cell_key.style,
            graduated=True,
            calibration_band=self._band(stats.shrunk_net_r),
            liquidity_state=liquidity_state,
            n_eff=stats.n_eff,
            gross_r_mean=stats.shrunk_net_r + stats.mean_cost_r,
            cost_r=stats.mean_cost_r,
            # Slice-5: realized perpetual funding is now folded into each closing fill's ``net_pnl``
            # (effect_store), so it is ALREADY inside ``shrunk_net_r`` here (net_r = net_pnl / risk) and
            # therefore inside ``gross_r_mean`` (= shrunk_net_r + mean_cost_r) — ``gross_r_mean`` is
            # "price P&L + realized funding, ex-fees", NOT pure price alpha (funding rides in gross, not
            # in ``cost_r`` which sums fees only). ``EdgeEstimate.funding_r`` is a DIFFERENT axis — a
            # forward EV drag SUBTRACTED at scenario/edge.py:111 (``expected_net = gross - cost -
            # funding``) and edge.py:168. Setting it to the realized funding would DOUBLE-count
            # (subtract funding a second time from a net-R that already reflects it); the edge cost
            # identity (edge.py:112) is fail-closed and would RAISE rather than silently double-count.
            # It stays 0.0 by design — funding reaches the calibrated edge through net_r/gross, exactly
            # as fees do. A future forward-funding model must rebuild gross_r_mean to EXCLUDE funding
            # before populating this slot.
            funding_r=0.0,
            net_r_mean=stats.shrunk_net_r,
            # TAIL-COST LCB (audit 2026-09-05). ``cost_r_tail`` used to publish the MEAN cost, which
            # made ``EdgeEstimate``'s tail-cost identity degenerate (tail == mean) and understated the
            # cost the pessimistic branch is supposed to price — ``economically_selectable`` reads
            # this field as a TAIL. The pair below is the only assignment that keeps every invariant:
            #   * ``gross_r_lcb`` stays MEAN-based (gross = net + the cost actually paid on average),
            #     so ``gross_r_lcb <= gross_r_mean`` holds by ``shrunk_lcb <= shrunk_net_r``;
            #   * ``net_r_lcb`` is then that gross bound minus the TAIL, written in the same operand
            #     order as the invariant so the identity check is exact, not merely close;
            #   * ``net_r_lcb <= net_r_mean`` holds because ``cost_r_tail >= mean_cost_r`` by
            #     construction (``_CalibrationStats.cost_r_tail`` floors the order statistic at the
            #     mean), so the tail premium can only push the bound DOWN.
            # Publishing the tail on ``gross_r_lcb`` instead would raise: a fat tail plus a tight LCB
            # makes ``gross_r_lcb > gross_r_mean``.
            net_r_lcb=(stats.shrunk_lcb + stats.mean_cost_r) - stats.cost_r_tail,
            gross_r_lcb=stats.shrunk_lcb + stats.mean_cost_r,
            cost_r_tail=stats.cost_r_tail,
            capacity_notional=capacity_notional,
            calibrated_at=now,
            expires_at=expires_at,
            model_version=self._config.model_version,
            provenance=provenance,
        )


def resolve_edge_estimate(
    calibrated: Optional[EdgeEstimate],
    *,
    strategy_id: str,
    scenario_id: str,
    regime: str,
    side: Side,
    style: str,
    liquidity_state: str,
    calibrated_at: datetime,
    expires_at: datetime,
) -> EdgeEstimate:
    """Return a typed calibrated edge or a zero-sample bootstrap payload."""
    if calibrated is not None:
        expected = (
            strategy_id,
            scenario_id,
            regime,
            side,
            style,
            liquidity_state,
        )
        actual = (
            calibrated.strategy_id,
            calibrated.scenario_id,
            calibrated.regime,
            calibrated.side,
            calibrated.style,
            calibrated.liquidity_state,
        )
        if actual != expected:
            raise ValueError("calibrated edge lookup identity mismatch")
        return calibrated
    return EdgeEstimate(
        strategy_id=strategy_id,
        scenario_id=scenario_id,
        regime=regime,
        side=side,
        style=style,
        graduated=False,
        calibration_band=None,
        liquidity_state=liquidity_state,
        n_eff=0.0,
        gross_r_mean=0.0,
        cost_r=0.0,
        funding_r=0.0,
        net_r_mean=0.0,
        net_r_lcb=0.0,
        gross_r_lcb=0.0,
        cost_r_tail=0.0,
        capacity_notional=0.0,
        calibrated_at=calibrated_at,
        expires_at=expires_at,
        model_version="bootstrap-ungraduated-v1",
        provenance=("calibration:ungraduated",),
    )


__all__ = [
    "CalibrationConfig",
    "CalibrationOutcomeRefV1",
    "CalibrationStore",
    "GraduationCandidate",
    "GraduationState",
    "ShadowFillReader",
    "ShrinkageEstimate",
    "SqliteCalibrationStore",
    "derive_shrinkage_k",
    "resolve_edge_estimate",
]
