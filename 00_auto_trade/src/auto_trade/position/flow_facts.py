"""Pure 42i-h P2 forced-reduce detectors: ``ManageFrame`` + flow reads -> ``SituationFact``.

Goal.md §3 #8 (``ADVERSE_LIQUIDITY_SHIFT`` -> ``PARTIAL_EXIT``) and #9 (``REVERSAL_EVIDENCE`` ->
``EXIT_ONLY``) are the two P2 detector facts the hard/soft classifiers do NOT produce. This slice
(42i-h) adds both, sharing ONE caller-supplied flow-factor SSOT (no dualization):

* ``ADVERSE_LIQUIDITY_SHIFT`` (flow / positioning ONLY) — derivatives/order-flow crowd shift against
  the position. Fires when **>= ``adverse_min_factors`` (2)** of three flow factors co-fire:
    (a) OI unwind      — 1h ΔOI rolling z <= ``oi_unwind_z`` (-2.5) AND price adverse (price×OI decomp)
    (b) taker flip     — >= ``taker_min_run`` (3) consecutive adverse taker bars AND rolling z <= -1.5
    (c) funding crowding — held-side funding at >= ``funding_crowd_pct`` (95th) percentile AND price
                           adverse (sign-flip trigger is FORBIDDEN — research.md §3, a negative flip
                           coincides with local bottoms and would kill a winner at the low).
* ``REVERSAL_EVIDENCE`` (heterogeneous confluence) — a genuine trend reversal, NOT mere flow. Fires
  ONLY when **all three heterogeneous categories** confirm (research.md §4 "이질 카테고리 >=3"):
    (1) HTF (>=15m) reversal candle pattern AGAINST the position + volume expansion
    (2) momentum collapse (the 42i-c momentum evidence turned <= ``momentum_collapse`` against thesis)
    (3) >= 1 flow factor (the SAME (a)/(b)/(c) SSOT above).
  A 2-category confluence does NOT fire REVERSAL and is NOT downgraded to ADVERSE here — ADVERSE is
  the flow-only fact and is emitted independently by :func:`classify_adverse_situation` from its own
  >= 2-factor gate; the two detectors never re-label each other (lead override of research §4's
  "2->ADVERSE 강등", to keep the semantics disjoint: ADVERSE = flow, REVERSAL = reversal).

Discipline (mirrors :mod:`auto_trade.position.soft_facts` / :mod:`~.disqualifiers`):

* **Winner protection is paramount.** A P2 REVERSAL flattens (``EXIT_ONLY``) and a P2 ADVERSE trims
  (``PARTIAL_EXIT``); a false fire kills a winner, so every factor ABSTAINS on a missing/non-finite
  input (결측=발화 없음) and a **single candle can never fire REVERSAL** (the pattern needs >= 3 bars
  AND all three categories must confirm). No absolute price/OI threshold is invented — every gate is
  a rolling-distribution z / percentile the caller supplies (research.md §5 "percentile/z 만이 문헌-
  정합"; absolute % is explicitly forbidden).
* **Side-symmetric.** ``price_change_frac`` (signed) + ``side`` decides "adverse" INSIDE the detector,
  the taker run/z and funding percentile are re-oriented by ``side`` here, and the reversal pattern is
  matched for the OPPOSITE side — so a LONG and a mirrored SHORT produce mirrored facts (locked by
  test), and no orientation leaks to the producer.
* **Caller-supplied flow reads — WIRED AND LIVE (no longer a dormant seam).** research.md §5 requires
  the 1h-ΔOI / taker distributions be **self-measured from collected frames THEN confirmed** before any
  threshold is load-bearing, and inventing a rolling z with no measured distribution would violate 0-A
  (직관 하드코딩) and could trim winners on garbage z. So the detector stays a PURE function over
  caller-supplied :class:`FlowReads` (each field ``None`` -> that factor abstains) — but the producer it
  once waited for EXISTS and is injected: ``app/bootstrap.py`` builds a
  :class:`~auto_trade.app.flow_reader.FlowObservationReader` over the durable
  :class:`~auto_trade.storage.flow_observations.SqliteFlowObservationStore` history the scan lane writes,
  and passes it as ``flow_reads_source`` (``bootstrap.py:602``); ``app/manage_execution`` reads it at
  each frame watermark. Each derivation self-gates on its own min-n, so a read is ``None`` only while
  ITS window is thin — never because the wiring is missing. Live evidence (lead, journal 실측
  2026-07-26): ``ADVERSE_LIQUIDITY_SHIFT`` fired **102** times (so >= 2 flow factors really do co-fire
  live), ``REVERSAL_EVIDENCE`` **0** times — REVERSAL additionally needs categories (1) HTF pattern +
  volume expansion and (2) momentum collapse to co-occur, and WHICH of those was missing is unmeasured
  (not asserted here). Thresholds remain 09-IC forward-tuning dials throughout.
* **Bar-aligned flow is annotated, not judged (DC-2).** The HTF window already passed in carries the
  per-bar taker aggregates, so :func:`bar_flow_evidence` attaches the bar-level readings (imbalance,
  robust delta z, CVD 빗각, price-vs-CVD rank gap) to a fact that ALREADY fired. That distribution is
  unmeasured, so it gates nothing: both detectors' firing conditions are byte-identical with or without
  it (mutation-locked by test). Promoting any of these readings to a factor requires a measured
  distribution first — the same rule the ``FlowReads`` thresholds live under.

The ``EXIT_ONLY`` a fired REVERSAL routes to is a *terminal* exit ONLY: the opposite (reverse) entry
must re-enter through a fresh 03->07 pipeline in a NEW frame (Goal.md §1 REVERSE / §9 #5, research §6).
08 emits no opposite entry here — that "종결 전 반대 진입 0" invariant is M6's (secondary/reverse)
responsibility; this detector only produces the terminal-exit fact.

No I/O, no env, no order submission — reads the frame + caller-supplied scalars only.
"""

from __future__ import annotations

import math
import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Sequence, Tuple

from auto_trade.position.models import Situation, SituationFact
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.position.ports import ManageFrame
from auto_trade.position.soft_facts import _finite
from auto_trade.market_data.horizons import CVD_DIVERGENCE
from auto_trade.market_data.indicators import build_bar_flow_facts
from auto_trade.market_data.models import CandleBar, timeframe_of
from auto_trade.strategies.models import Side
from auto_trade.strategies.pattern_primitives import directional_reversal_pattern


@dataclass(frozen=True)
class AdverseFlowConfig:
    """Validated flow-factor thresholds (SoftFactConfig/DisqualifierConfig pattern).

    Every default is the research-consensus METHOD anchor (rolling z / percentile), NOT a measured
    magnitude — the real distributions are self-measured from collected frames before the thresholds
    are load-bearing (research.md §5, "미실측=미확정"). All are 09-IC forward-tuning dials.
    """

    # (a) OI unwind — 1h ΔOI rolling z gate (research.md §3.1 "z<=-2.5~-3"). Must be finite negative:
    # an unwind is a LOW z (open interest bleeding out), so the gate sits on the negative tail. NOT an
    # absolute % (explicitly forbidden). Paired with a price-adverse gate (price×OI 4-quadrant decomp).
    oi_unwind_z: float = -2.5
    # (b) taker flip — minimum consecutive adverse taker bars (research.md §3.2 ">=3봉@5m") ...
    taker_min_run: int = 3
    # ... AND the adverse-oriented taker rolling z gate ("z<=-1.5~-2"). Finite negative (adverse tail).
    taker_flip_z: float = -1.5
    # (c) funding crowding — held-side funding percentile within its 30d distribution (research.md §3.3
    # "보유 방향 funding >=95pct"). Must be strictly above the 0.5 median so the LONG (>= pct) and SHORT
    # (<= 1-pct) crowding bands never overlap. Paired with a price-adverse gate (역행 시작); a bare
    # funding sign-flip is FORBIDDEN (research.md §3.3 — flip coincides with local bottoms).
    funding_crowd_pct: float = 0.95
    # ADVERSE fires when at least this many of the three factors co-fire (research.md §3 ">=2 합류").
    adverse_min_factors: int = 2

    def __post_init__(self) -> None:
        for name in ("oi_unwind_z", "taker_flip_z"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value >= 0
            ):
                raise ValueError(f"{name} must be a finite negative z (adverse tail)")
        if isinstance(self.taker_min_run, bool) or not isinstance(self.taker_min_run, int) or self.taker_min_run < 1:
            raise ValueError("taker_min_run must be a positive integer")
        if (
            isinstance(self.funding_crowd_pct, bool)
            or not isinstance(self.funding_crowd_pct, (int, float))
            or not math.isfinite(self.funding_crowd_pct)
            or not 0.5 < self.funding_crowd_pct <= 1.0
        ):
            raise ValueError("funding_crowd_pct must be in (0.5, 1.0]")
        if (
            isinstance(self.adverse_min_factors, bool)
            or not isinstance(self.adverse_min_factors, int)
            or not 2 <= self.adverse_min_factors <= 3
        ):
            raise ValueError("adverse_min_factors must be 2 or 3")


@dataclass(frozen=True)
class ReversalConfig:
    """Validated reversal-confluence thresholds (09-IC forward-tuning dials)."""

    # (2) momentum collapse — the 42i-c momentum evidence (side-normalized to [-1, +1], +1 = thesis
    # aligned) turned MEANINGFULLY against the thesis. Must be finite and in [-1, 0): a mild negative
    # (e.g. -0.3) is a HEALTHY_PULLBACK (soft_facts, structure holds), not a reversal — the reversal
    # gate requires a strong collapse. -0.5 is the conservative mid-adverse anchor, a 09-IC dial.
    momentum_collapse: float = -0.5
    # (1) volume expansion — the last closed HTF bar's volume must exceed this multiple of the prior
    # window mean (a reversal candle on expanding volume, research.md §4). > 1.0 (expansion, not merely
    # average). Forward-tuning dial (research pins no magnitude).
    vol_expansion_mult: float = 1.5
    # Prior-window length (in bars) for the volume baseline, and the minimum prior bars required to
    # compute a meaningful baseline (fewer -> the volume read abstains, so category (1) abstains).
    vol_lookback: int = 20
    vol_min_bars: int = 5

    def __post_init__(self) -> None:
        if (
            isinstance(self.momentum_collapse, bool)
            or not isinstance(self.momentum_collapse, (int, float))
            or not math.isfinite(self.momentum_collapse)
            or not -1.0 <= self.momentum_collapse < 0.0
        ):
            raise ValueError("momentum_collapse must be finite and in [-1, 0)")
        if (
            isinstance(self.vol_expansion_mult, bool)
            or not isinstance(self.vol_expansion_mult, (int, float))
            or not math.isfinite(self.vol_expansion_mult)
            or self.vol_expansion_mult <= 1.0
        ):
            raise ValueError("vol_expansion_mult must be finite and > 1.0")
        for name in ("vol_lookback", "vol_min_bars"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.vol_min_bars > self.vol_lookback:
            raise ValueError("vol_min_bars must not exceed vol_lookback")


@dataclass(frozen=True)
class FlowMetricEvidence:
    """Compact provenance for one derived flow read.

    The durable decision context needs to distinguish a measured non-fire from an unavailable
    statistic.  Raw arrays stay in the observation store; this object records the sufficient
    summary and a digest of the exact point-in-time sample used by the reader.
    """

    metric_id: str
    status: str
    value: Optional[float]
    sample_n: int
    baseline_n: int
    minimum_n: int
    window_seconds: float
    window_start_epoch: float
    window_end_epoch: float
    support_start_epoch: float
    support_end_epoch: float
    available_at_epoch: Optional[float] = None
    current_raw: Optional[float] = None
    lag_raw: Optional[float] = None
    baseline_center: Optional[float] = None
    baseline_scale: Optional[float] = None
    sample_digest: str = ""
    missing_reason: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.metric_id:
            raise ValueError("metric_id must be non-empty")
        if self.status not in {"measured", "unevaluable"}:
            raise ValueError("status must be measured or unevaluable")
        for name in ("sample_n", "baseline_n", "minimum_n"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if not math.isfinite(self.window_seconds) or self.window_seconds <= 0:
            raise ValueError("window_seconds must be finite and positive")
        if (
            not math.isfinite(self.window_start_epoch)
            or not math.isfinite(self.window_end_epoch)
            or self.window_end_epoch < self.window_start_epoch
        ):
            raise ValueError("evidence window epochs are invalid")
        if (
            not math.isfinite(self.support_start_epoch)
            or not math.isfinite(self.support_end_epoch)
            or self.support_end_epoch < self.support_start_epoch
            or self.support_start_epoch > self.window_start_epoch
            or self.support_end_epoch < self.window_end_epoch
        ):
            raise ValueError("evidence support window must cover the derivation window")
        if self.available_at_epoch is not None and (
            isinstance(self.available_at_epoch, bool)
            or not math.isfinite(self.available_at_epoch)
            or self.available_at_epoch > self.support_end_epoch
        ):
            raise ValueError("available_at_epoch must be finite and within the PIT ceiling")
        for name in ("value", "current_raw", "lag_raw", "baseline_center", "baseline_scale"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not math.isfinite(value)):
                raise ValueError(f"{name} must be finite when present")
        if not self.sample_digest:
            raise ValueError("sample_digest must be non-empty")
        if self.status == "measured":
            if self.value is None or self.missing_reason is not None:
                raise ValueError("measured evidence requires value and no missing_reason")
        elif not self.missing_reason:
            raise ValueError("unevaluable evidence requires missing_reason")


@dataclass(frozen=True)
class FlowReads:
    """Caller-supplied rolling-distribution flow reads (each ``None`` -> that factor abstains).

    RAW / signed values — the detector applies ``side`` internally so side-symmetry is owned here (not
    the producer). Every field is a self-measured rolling statistic (research.md §5), filled live by
    :class:`~auto_trade.app.flow_reader.FlowObservationReader` over the durable flow-observation history
    (injected at ``app/bootstrap.py:602``). A field is ``None`` only when ITS own derivation abstained —
    below its min-n, no lagged partner, or a store fault the app swallows fail-soft — so an absent read
    means "that statistic is not trustworthy yet on this frame", never "nothing produces it".
    """

    # Rolling z-score of the 1h open-interest change (coin units, as ``binance_rest`` already reports).
    oi_delta_z: Optional[float] = None
    # Signed 1h price return (fraction). Adverse = opposes the position side (long: < 0, short: > 0).
    # Shared by the OI-unwind and funding-crowding price-adverse gates.
    price_change_frac: Optional[float] = None
    # Rolling z-score of the taker buy/sell ratio (> 0 = more aggressive BUYING than usual).
    taker_ratio_z: Optional[float] = None
    # SIGNED consecutive-run of the taker imbalance: +N = N bars of net buying, -N = N bars of net
    # selling. The detector converts it to an adverse-run by side (long: selling run, short: buying).
    taker_ratio_run_signed: Optional[int] = None
    # Percentile RANK of the current funding within its 30d distribution ([0, 1]; 0 = most negative,
    # 1 = most positive). The detector re-orients "held-side crowding" by side.
    funding_pct_rank: Optional[float] = None
    # Point-in-time compact summaries for the five values above.  Empty preserves compatibility for
    # pure callers/tests that construct FlowReads directly; the production reader always supplies it.
    evidence: Tuple[FlowMetricEvidence, ...] = ()
    source_status: str = "direct"
    source_reason: Optional[str] = None

    def __post_init__(self) -> None:
        if not all(isinstance(item, FlowMetricEvidence) for item in self.evidence):
            raise ValueError("evidence must contain FlowMetricEvidence values")
        metric_ids = tuple(item.metric_id for item in self.evidence)
        if len(metric_ids) != len(set(metric_ids)):
            raise ValueError("flow evidence metric_id values must be unique")
        if self.source_status not in {"direct", "measured", "unwired", "error"}:
            raise ValueError("flow reads source_status is invalid")
        if self.source_status in {"unwired", "error"} and not self.source_reason:
            raise ValueError("unwired/error flow reads require source_reason")
        if self.source_reason is not None and not self.source_reason.strip():
            raise ValueError("source_reason must be non-empty when present")


class FactorEvaluationState(str, Enum):
    FIRED = "fired"
    NOT_FIRED = "not_fired"
    UNEVALUABLE = "unevaluable"


FLOW_FACTOR_IDS = ("oi_unwind", "taker_flip", "funding_crowding")


@dataclass(frozen=True)
class FlowFactorEvaluation:
    """Three-state result from one market-flow predicate."""

    factor_id: str
    state: FactorEvaluationState
    evidence_refs: Tuple[str, ...]
    reason: str
    input_digest: str

    def __post_init__(self) -> None:
        if self.factor_id not in FLOW_FACTOR_IDS or not isinstance(
            self.state, FactorEvaluationState
        ):
            raise ValueError("factor evaluation id/state is invalid")
        if not self.reason or not self.input_digest:
            raise ValueError("factor evaluation reason must be non-empty")
        if not all(isinstance(ref, str) and ref for ref in self.evidence_refs):
            raise ValueError("factor evaluation evidence refs must be non-empty strings")
        if self.state is FactorEvaluationState.FIRED:
            if not self.evidence_refs:
                raise ValueError("a fired flow factor must carry evidence refs")
        elif self.evidence_refs:
            raise ValueError("a non-fired flow factor cannot carry evidence refs")
        if len(self.input_digest) != 64 or any(
            char not in "0123456789abcdef" for char in self.input_digest
        ):
            raise ValueError("factor evaluation input_digest must be lowercase sha256")


def _fmt(value: float) -> str:
    return f"{value:.6g}"


def _finite_int(value: Optional[int]) -> Optional[int]:
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _price_adverse(price_change_frac: float, side: Side) -> bool:
    """True when a signed price move opposes the held position (long: down, short: up)."""
    return price_change_frac < 0 if side is Side.LONG else price_change_frac > 0


def _oi_unwind(frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig) -> Optional[str]:
    z = _finite(reads.oi_delta_z)
    price = _finite(reads.price_change_frac)
    if z is None or price is None:
        return None
    if z <= config.oi_unwind_z and _price_adverse(price, frame.position.side):
        return f"oi_unwind:z={_fmt(z)},dprice={_fmt(price)}"
    return None


def _taker_flip(frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig) -> Optional[str]:
    run = _finite_int(reads.taker_ratio_run_signed)
    z = _finite(reads.taker_ratio_z)
    if run is None or z is None:
        return None
    side = frame.position.side
    # Re-orient to the adverse direction by side: a LONG suffers a SELLING run (negative signed run)
    # and a LOW buy/sell z; a SHORT suffers a BUYING run (positive signed run) and a HIGH z.
    adverse_run = -run if side is Side.LONG else run
    adverse_z = z if side is Side.LONG else -z
    if adverse_run >= config.taker_min_run and adverse_z <= config.taker_flip_z:
        return f"taker_flip:run={run},z={_fmt(z)}"
    return None


def _funding_crowding(
    frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig
) -> Optional[str]:
    rank = _finite(reads.funding_pct_rank)
    price = _finite(reads.price_change_frac)
    if rank is None or price is None or not 0.0 <= rank <= 1.0:
        return None
    side = frame.position.side
    # Held-side crowding: a LONG is crowded when funding sits at the TOP of its range (longs paying),
    # a SHORT when funding sits at the BOTTOM (shorts paying) — the mirror percentile.
    crowded = (
        rank >= config.funding_crowd_pct
        if side is Side.LONG
        else rank <= (1.0 - config.funding_crowd_pct)
    )
    if crowded and _price_adverse(price, side):
        return f"funding_crowding:rank={_fmt(rank)},dprice={_fmt(price)}"
    return None


def evaluate_flow_factors(
    frame: ManageFrame,
    reads: FlowReads,
    config: AdverseFlowConfig,
) -> Tuple[FlowFactorEvaluation, ...]:
    """Evaluate every flow predicate exactly once without collapsing unavailable into non-fire."""
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(reads, FlowReads):
        raise ValueError("reads must be a FlowReads")
    if not isinstance(config, AdverseFlowConfig):
        raise ValueError("config must be an AdverseFlowConfig")

    input_digest = _factor_input_digest(frame, reads, config)
    evaluations: List[FlowFactorEvaluation] = []

    oi_missing = tuple(
        name
        for name, value in (
            ("oi_delta_z", _finite(reads.oi_delta_z)),
            ("price_change_frac", _finite(reads.price_change_frac)),
        )
        if value is None
    )
    oi_detail = _oi_unwind(frame, reads, config) if not oi_missing else None
    evaluations.append(
        FlowFactorEvaluation(
            factor_id="oi_unwind",
            state=(
                FactorEvaluationState.UNEVALUABLE
                if oi_missing
                else FactorEvaluationState.FIRED
                if oi_detail is not None
                else FactorEvaluationState.NOT_FIRED
            ),
            evidence_refs=((oi_detail,) if oi_detail is not None else ()),
            reason=(
                f"missing:{','.join(oi_missing)}"
                if oi_missing
                else oi_detail or "threshold_not_met"
            ),
            input_digest=input_digest,
        )
    )

    run = _finite_int(reads.taker_ratio_run_signed)
    taker_z = _finite(reads.taker_ratio_z)
    taker_missing = tuple(
        name
        for name, value in (("taker_ratio_run_signed", run), ("taker_ratio_z", taker_z))
        if value is None
    )
    taker_detail = _taker_flip(frame, reads, config) if not taker_missing else None
    evaluations.append(
        FlowFactorEvaluation(
            factor_id="taker_flip",
            state=(
                FactorEvaluationState.UNEVALUABLE
                if taker_missing
                else FactorEvaluationState.FIRED
                if taker_detail is not None
                else FactorEvaluationState.NOT_FIRED
            ),
            evidence_refs=((taker_detail,) if taker_detail is not None else ()),
            reason=(
                f"missing:{','.join(taker_missing)}"
                if taker_missing
                else taker_detail or "threshold_not_met"
            ),
            input_digest=input_digest,
        )
    )

    rank = _finite(reads.funding_pct_rank)
    price = _finite(reads.price_change_frac)
    funding_missing = tuple(
        name
        for name, value in (("funding_pct_rank", rank), ("price_change_frac", price))
        if value is None
    )
    funding_invalid = rank is not None and not 0.0 <= rank <= 1.0
    funding_detail = (
        _funding_crowding(frame, reads, config)
        if not funding_missing and not funding_invalid
        else None
    )
    evaluations.append(
        FlowFactorEvaluation(
            factor_id="funding_crowding",
            state=(
                FactorEvaluationState.UNEVALUABLE
                if funding_missing or funding_invalid
                else FactorEvaluationState.FIRED
                if funding_detail is not None
                else FactorEvaluationState.NOT_FIRED
            ),
            evidence_refs=((funding_detail,) if funding_detail is not None else ()),
            reason=(
                f"missing:{','.join(funding_missing)}"
                if funding_missing
                else "invalid:funding_pct_rank"
                if funding_invalid
                else funding_detail or "threshold_not_met"
            ),
            input_digest=input_digest,
        )
    )
    return tuple(evaluations)


def _factor_input_digest(frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig) -> str:
    payload = {
        "side": frame.position.side.value,
        "reads": {
            "oi_delta_z": reads.oi_delta_z,
            "price_change_frac": reads.price_change_frac,
            "taker_ratio_z": reads.taker_ratio_z,
            "taker_ratio_run_signed": reads.taker_ratio_run_signed,
            "funding_pct_rank": reads.funding_pct_rank,
        },
        "config": {
            "oi_unwind_z": config.oi_unwind_z,
            "taker_min_run": config.taker_min_run,
            "taker_flip_z": config.taker_flip_z,
            "funding_crowd_pct": config.funding_crowd_pct,
            "adverse_min_factors": config.adverse_min_factors,
        },
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _resolved_factor_evaluations(
    frame: ManageFrame,
    reads: FlowReads,
    config: AdverseFlowConfig,
    evaluations: Optional[Sequence[FlowFactorEvaluation]],
) -> Tuple[FlowFactorEvaluation, ...]:
    resolved = tuple(evaluations) if evaluations is not None else evaluate_flow_factors(frame, reads, config)
    if not all(isinstance(item, FlowFactorEvaluation) for item in resolved):
        raise ValueError("factor_evaluations must contain FlowFactorEvaluation values")
    expected_ids = set(FLOW_FACTOR_IDS)
    actual_ids = [item.factor_id for item in resolved]
    if len(actual_ids) != len(expected_ids) or set(actual_ids) != expected_ids:
        raise ValueError("factor_evaluations must contain each canonical factor exactly once")
    expected_digest = _factor_input_digest(frame, reads, config)
    if any(item.input_digest != expected_digest for item in resolved):
        raise ValueError("factor_evaluations do not match the supplied reads/config")
    return resolved


def validate_flow_factor_evaluations(
    frame: ManageFrame,
    reads: FlowReads,
    config: AdverseFlowConfig,
    evaluations: Sequence[FlowFactorEvaluation],
) -> Tuple[FlowFactorEvaluation, ...]:
    """Bind an externally carried evaluation batch to its exact frame/reads/config inputs."""
    resolved = _resolved_factor_evaluations(frame, reads, config, evaluations)
    expected = evaluate_flow_factors(frame, reads, config)
    if resolved != expected:
        raise ValueError("flow factor evaluations differ from canonical recomputation")
    return resolved


def _flow_factor_details(
    frame: ManageFrame,
    reads: FlowReads,
    config: AdverseFlowConfig,
    evaluations: Optional[Sequence[FlowFactorEvaluation]] = None,
) -> List[str]:
    """The fired flow-factor evidence details (SSOT shared by ADVERSE and REVERSAL category (3))."""
    resolved = _resolved_factor_evaluations(frame, reads, config, evaluations)
    return [
        ref
        for item in resolved
        if item.state is FactorEvaluationState.FIRED
        for ref in item.evidence_refs
    ]


def evaluate_adverse_situation(
    frame: ManageFrame,
    *,
    flow_reads: FlowReads,
    config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
    factor_evaluations: Optional[Sequence[FlowFactorEvaluation]] = None,
) -> tuple[SituationFact, ...]:
    """Emit 0-or-1 ``ADVERSE_LIQUIDITY_SHIFT`` (P2 PARTIAL_EXIT) from the flow factors (pure).

    Returns a single-element tuple when at least ``adverse_min_factors`` (2) factors co-fire, else
    an empty tuple. S8 (가산): OPPOSITE-side signal flow running above its measured base rate
    (``opposite_flow_excess`` — signal_flow.flow_excess, all measured quantities) counts as one
    additional factor beside the three market-flow factors — the min stays 2, so the seam is purely
    ADDITIVE evidence (None/False = the pre-S8 three-factor read, byte-identical). Flow-only
    otherwise: never reads the reversal pattern / momentum (REVERSAL's confluence). Every factor
    abstains on a missing read.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(flow_reads, FlowReads):
        raise ValueError("flow_reads must be a FlowReads")
    if not isinstance(config, AdverseFlowConfig):
        raise ValueError("config must be an AdverseFlowConfig")
    resolved_evaluations = _resolved_factor_evaluations(
        frame, flow_reads, config, factor_evaluations
    )
    details = _flow_factor_details(frame, flow_reads, config, resolved_evaluations)
    if opposite_flow_excess is True:
        details = (*details, "opposite_flow:excess")
    fired_factor_count = sum(
        item.state is FactorEvaluationState.FIRED for item in resolved_evaluations
    )
    if opposite_flow_excess is True:
        fired_factor_count += 1
    unknown_count = sum(
        item.state is FactorEvaluationState.UNEVALUABLE for item in resolved_evaluations
    ) + int(opposite_flow_excess is None)
    state = (
        PredicateState.FIRED
        if fired_factor_count >= config.adverse_min_factors
        else PredicateState.UNEVALUABLE
        if fired_factor_count + unknown_count >= config.adverse_min_factors
        else PredicateState.NOT_FIRED
    )
    return build_producer_batch(
        producer_id="manage.adverse_flow",
        producer_version="adverse_flow.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "flow_reads": flow_reads,
            "config": config,
            "opposite_flow_excess": opposite_flow_excess,
            "factor_evaluations": resolved_evaluations,
        },
        rows=((
            "adverse_liquidity_shift",
            Situation.ADVERSE_LIQUIDITY_SHIFT,
            state,
            "factor_quorum_fired" if state is PredicateState.FIRED else (
                "factor_quorum_unevaluable" if state is PredicateState.UNEVALUABLE
                else "factor_quorum_false"
            ),
            (f"frame:{frame.frame_id}", *details) if state is PredicateState.FIRED else (),
        ),),
    )


def classify_adverse_situation(
    frame: ManageFrame,
    *,
    flow_reads: FlowReads,
    config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
    factor_evaluations: Optional[Sequence[FlowFactorEvaluation]] = None,
) -> tuple[SituationFact, ...]:
    """Compatibility fact projection of :func:`evaluate_adverse_situation`."""
    return evaluate_adverse_situation(
        frame,
        flow_reads=flow_reads,
        config=config,
        opposite_flow_excess=opposite_flow_excess,
        factor_evaluations=factor_evaluations,
    ).facts


def _volume_expanded(candles: Sequence[CandleBar], config: ReversalConfig) -> Optional[bool]:
    """Whether the last closed bar's volume exceeds the prior-window baseline, or ``None`` (abstain).

    ``None`` when fewer than ``vol_min_bars`` prior bars exist (no meaningful baseline) or the baseline
    is non-positive — category (1) then abstains rather than fabricating an expansion.
    """
    n = len(candles)
    if n < config.vol_min_bars + 1:
        return None
    window = candles[-(config.vol_lookback + 1) : -1] if n > config.vol_lookback else candles[:-1]
    vols = [float(bar.volume) for bar in window]
    if not vols:
        return None
    mean_vol = sum(vols) / len(vols)
    if not math.isfinite(mean_vol) or mean_vol <= 0:
        return None
    last = float(candles[-1].volume)
    return last >= config.vol_expansion_mult * mean_vol


def bar_flow_evidence(candles: Sequence[CandleBar]) -> Tuple[str, ...]:
    """RECORD-ONLY per-bar order-flow companion ref for a fired fact (never a firing input).

    The HTF window this detector already reads carries the DC-1 taker aggregates (the same kline
    response the OHLCV came from), so the bar-aligned flow readings — taker imbalance, robust delta z,
    CVD 빗각, price-vs-CVD rank gap — are available here at zero extra cost and with none of the 5m
    bucket lag of the ``FlowReads`` series. They are attached as an ANNOTATION on a fact that already
    fired, deliberately NOT as a factor:

    * no threshold is invented (0-A) — the live distribution of these bar-level reads is unmeasured, and
      a gate built on a guessed magnitude could trim/flatten a winner on garbage;
    * so the firing conditions of BOTH detectors stay byte-identical (mutation-locked by test), and the
      readings only ride along on the elected decision's evidence for later measurement.

    Derived through the ONE observe organ (:func:`~auto_trade.market_data.indicators.build_bar_flow_facts`)
    — no manage-local dialect of the delta math. Returns ``()`` when every member abstains (a window
    whose source carried no taker aggregate, or one shorter than the organ's lookback), so a pre-DC-1
    caller's evidence set is unchanged.
    """
    # 플로우 지평은 TF 별 정책(``horizons.CVD_DIVERGENCE``)에서 오므로 창의 TF 를 알아야 한다.
    # 호출자가 TF 를 들고 있지 않으므로 **봉 자체에서** 읽는다(``timeframe_of``) — cadence 가
    # 섞였거나 정책이 모르는 TF 면 주석 자체를 달지 않는다(추정 TF 로 지평을 지어내지 않는다).
    timeframe = timeframe_of(candles)
    if timeframe is None or timeframe not in CVD_DIVERGENCE:
        return ()
    facts = build_bar_flow_facts(candles, tf=timeframe)
    parts = [
        f"{name}={_fmt(value)}"
        for name, value in (
            ("ratio", facts.delta_ratio),
            ("z", facts.delta_z),
            ("cvd_slope", facts.cvd_slope),
            ("div", facts.divergence),
        )
        if value is not None
    ]
    if not parts:
        return ()
    if facts.delta_z is not None:
        # A z read without its sample size invites the reader to compare it against a z measured over
        # a different HTF window, so the two travel together (same rule the durable observation plane
        # follows in ``app/scan.py::_summarize_bar_flow``).
        parts.append(f"zn={facts.delta_z_baseline_bars}")
    return (f"bar_flow:{','.join(parts)}",)


def _htf_reversal_pattern(
    htf_candles: Sequence[CandleBar], side: Side, config: ReversalConfig
) -> Optional[str]:
    """Category (1): an HTF reversal candle AGAINST the position + volume expansion, or ``None``.

    The reversal pattern is matched for the OPPOSITE side (a bearish pattern threatens a LONG, a
    bullish pattern a SHORT) via the reused :func:`directional_reversal_pattern` (>= 3 bars — a single
    candle can never satisfy this), AND the volume must have expanded. Missing either -> ``None``.
    """
    bars = tuple(htf_candles)
    reversal_side = Side.SHORT if side is Side.LONG else Side.LONG
    if not directional_reversal_pattern(bars, reversal_side):
        return None
    expanded = _volume_expanded(bars, config)
    if expanded is not True:
        return None
    return f"reversal_pattern:{reversal_side.value},vol_expanded"


def _momentum_collapsed(momentum_value: Optional[float], config: ReversalConfig) -> Optional[str]:
    """Category (2): the 42i-c momentum evidence collapsed against the thesis, or ``None`` (abstain)."""
    momentum = _finite(momentum_value)
    if momentum is None:
        return None
    if momentum <= config.momentum_collapse:
        return f"momentum_collapse:{_fmt(momentum)}"
    return None


@dataclass(frozen=True)
class ReversalCategoryEvaluation:
    category_id: str
    state: FactorEvaluationState
    evidence_refs: Tuple[str, ...] = ()


def evaluate_reversal_categories(
    frame: ManageFrame,
    *,
    htf_candles: Sequence[CandleBar],
    momentum_value: Optional[float],
    flow_reads: FlowReads,
    reversal_config: ReversalConfig,
    flow_config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
    factor_evaluations: Optional[Sequence[FlowFactorEvaluation]] = None,
) -> tuple[ReversalCategoryEvaluation, ...]:
    """Evaluate the four reversal categories without collapsing unknown into false."""

    side = frame.position.side
    bars = tuple(htf_candles)
    pattern_ref = _htf_reversal_pattern(bars, side, reversal_config)
    if pattern_ref is not None:
        pattern_state = FactorEvaluationState.FIRED
    elif len(bars) < max(3, reversal_config.vol_min_bars + 1):
        pattern_state = FactorEvaluationState.UNEVALUABLE
    else:
        pattern_state = FactorEvaluationState.NOT_FIRED

    momentum_ref = _momentum_collapsed(momentum_value, reversal_config)
    momentum_state = (
        FactorEvaluationState.UNEVALUABLE
        if _finite(momentum_value) is None
        else (
            FactorEvaluationState.FIRED
            if momentum_ref is not None
            else FactorEvaluationState.NOT_FIRED
        )
    )
    evaluations = (
        tuple(factor_evaluations)
        if factor_evaluations is not None
        else evaluate_flow_factors(frame, flow_reads, flow_config)
    )
    flow_details = _flow_factor_details(frame, flow_reads, flow_config, evaluations)
    if flow_details:
        flow_state = FactorEvaluationState.FIRED
    elif any(item.state is FactorEvaluationState.UNEVALUABLE for item in evaluations):
        flow_state = FactorEvaluationState.UNEVALUABLE
    else:
        flow_state = FactorEvaluationState.NOT_FIRED
    opposite_state = (
        FactorEvaluationState.UNEVALUABLE
        if opposite_flow_excess is None
        else (
            FactorEvaluationState.FIRED
            if opposite_flow_excess
            else FactorEvaluationState.NOT_FIRED
        )
    )
    return (
        ReversalCategoryEvaluation(
            "htf_pattern", pattern_state, () if pattern_ref is None else (pattern_ref,)
        ),
        ReversalCategoryEvaluation(
            "momentum", momentum_state, () if momentum_ref is None else (momentum_ref,)
        ),
        ReversalCategoryEvaluation(
            "flow", flow_state, tuple(flow_details)
        ),
        ReversalCategoryEvaluation(
            "opposite_flow",
            opposite_state,
            ("opposite_flow:excess",)
            if opposite_state is FactorEvaluationState.FIRED
            else (),
        ),
    )


def evaluate_reversal_situation(
    frame: ManageFrame,
    *,
    htf_candles: Sequence[CandleBar],
    momentum_value: Optional[float],
    flow_reads: FlowReads,
    reversal_config: ReversalConfig,
    flow_config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
    factor_evaluations: Optional[Sequence[FlowFactorEvaluation]] = None,
    category_evaluations: Optional[Sequence[ReversalCategoryEvaluation]] = None,
) -> ProducerEvaluationBatchV1:
    """Emit 0-or-1 ``REVERSAL_EVIDENCE`` (P2 EXIT_ONLY) from a >= 3-category confluence (pure).

    S8 (스위칭 점화 — ≥3 요구 불변): FOUR heterogeneous categories are now available — (1) HTF
    reversal pattern + volume expansion, (2) momentum collapse, (3) >= 1 flow factor,
    (4) OPPOSITE-side signal flow running above its own measured base rate
    (``opposite_flow_excess`` — the S7 arrival plane judged by ``signal_flow.flow_excess``, all
    quantities measured, no invented threshold) — and the fact fires when **at least THREE**
    confirm. The bar itself never drops (a 2-category confluence still emits nothing — lock-tested)
    and the pre-S8 caller (``opposite_flow_excess=None`` = unconfirmed 4th) needs all three original
    categories exactly as before, byte-identically. What changes is the IGNITION: live 실측 had
    REVERSAL at 0 fires because category (1)+(2) rarely co-confirm with (3); the strategy layer
    re-firing the OPPOSITE side is the independent evidence §5.7 named as the missing 점화원.

    ``momentum_value`` is the SAME 42i-c momentum evidence the soft classifier / conviction consume
    (single source, no dualization); ``flow_reads`` is the SAME SSOT ADVERSE reads.

    Heterogeneity honesty (검수 S2 — 문서 lock): categories (3) and (4) are POSITIVELY correlated
    by construction — opposite-side scenarios materialize from the same klines/flow that produce the
    (3) factors — so "≥3 heterogeneous" is weaker than four fully independent witnesses (V3 carries
    no cross-category ρ̂ yet; the journal's S8 keys exist precisely so the census can measure it).
    The same excess read may also confirm ADVERSE and REVERSAL on ONE tick (one shared input, two
    P2 detectors) — the journal shows both with the same ``signal_opposite_excess``, so a reader
    must not count them as two independent confirmations.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(flow_reads, FlowReads):
        raise ValueError("flow_reads must be a FlowReads")
    if not isinstance(reversal_config, ReversalConfig):
        raise ValueError("reversal_config must be a ReversalConfig")
    if not isinstance(flow_config, AdverseFlowConfig):
        raise ValueError("flow_config must be an AdverseFlowConfig")
    categories = (
        tuple(category_evaluations)
        if category_evaluations is not None
        else evaluate_reversal_categories(
            frame,
            htf_candles=htf_candles,
            momentum_value=momentum_value,
            flow_reads=flow_reads,
            reversal_config=reversal_config,
            flow_config=flow_config,
            opposite_flow_excess=opposite_flow_excess,
            factor_evaluations=factor_evaluations,
        )
    )
    if tuple(item.category_id for item in categories) != (
        "htf_pattern",
        "momentum",
        "flow",
        "opposite_flow",
    ):
        raise ValueError("reversal category evaluations are incomplete")
    # >= 3 heterogeneous categories required (research.md §4 — the BAR is invariant; S8 only added
    # a 4th independent category to confirm against).
    confirmed = [
        item
        for item in categories
        if item.state is FactorEvaluationState.FIRED
    ]
    unknown_count = sum(
        item.state is FactorEvaluationState.UNEVALUABLE for item in categories
    )
    state = (
        PredicateState.FIRED
        if len(confirmed) >= 3
        else PredicateState.UNEVALUABLE
        if len(confirmed) + unknown_count >= 3
        else PredicateState.NOT_FIRED
    )
    refs = (
        (
            f"frame:{frame.frame_id}",
            *(ref for item in confirmed for ref in item.evidence_refs),
            *bar_flow_evidence(htf_candles),
        )
        if state is PredicateState.FIRED
        else ()
    )
    return build_producer_batch(
        producer_id="manage.reversal",
        producer_version="reversal.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "htf_candles": tuple(htf_candles),
            "momentum_value": momentum_value,
            "flow_reads": flow_reads,
            "reversal_config": reversal_config,
            "flow_config": flow_config,
            "opposite_flow_excess": opposite_flow_excess,
            "factor_evaluations": tuple(factor_evaluations or ()),
            "category_evaluations": categories,
        },
        rows=((
            "reversal_evidence",
            Situation.REVERSAL_EVIDENCE,
            state,
            "category_quorum_fired" if state is PredicateState.FIRED else (
                "category_quorum_unevaluable" if state is PredicateState.UNEVALUABLE
                else "category_quorum_false"
            ),
            refs,
        ),),
    )


def classify_reversal_situation(
    frame: ManageFrame,
    *,
    htf_candles: Sequence[CandleBar],
    momentum_value: Optional[float],
    flow_reads: FlowReads,
    reversal_config: ReversalConfig,
    flow_config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
    factor_evaluations: Optional[Sequence[FlowFactorEvaluation]] = None,
    category_evaluations: Optional[Sequence[ReversalCategoryEvaluation]] = None,
) -> tuple[SituationFact, ...]:
    """Compatibility fact projection of :func:`evaluate_reversal_situation`."""
    return evaluate_reversal_situation(
        frame,
        htf_candles=htf_candles,
        momentum_value=momentum_value,
        flow_reads=flow_reads,
        reversal_config=reversal_config,
        flow_config=flow_config,
        opposite_flow_excess=opposite_flow_excess,
        factor_evaluations=factor_evaluations,
        category_evaluations=category_evaluations,
    ).facts


__all__ = [
    "AdverseFlowConfig",
    "FactorEvaluationState",
    "FLOW_FACTOR_IDS",
    "FlowFactorEvaluation",
    "FlowMetricEvidence",
    "FlowReads",
    "ReversalConfig",
    "ReversalCategoryEvaluation",
    "bar_flow_evidence",
    "classify_adverse_situation",
    "classify_reversal_situation",
    "evaluate_adverse_situation",
    "evaluate_flow_factors",
    "evaluate_reversal_situation",
    "evaluate_reversal_categories",
    "validate_flow_factor_evaluations",
]
