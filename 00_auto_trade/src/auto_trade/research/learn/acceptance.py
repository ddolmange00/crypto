"""Frozen campaign acceptance contract and deterministic disposition."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import Callable, Mapping, Optional, Protocol, Sequence, Tuple

from auto_trade.research.learn.cross_symbol_predictive import BootstrapInterval, circular_block_ci
from auto_trade.research.learn.trials import Campaign, HoldoutAccess, TrialRecord


class AcceptanceDisposition(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class AcceptanceSpec:
    """Frozen ONE-SHOT campaign promotion contract.

    ``minimum_campaign_n_eff`` gates a campaign verdict against an untouched holdout (with DSR/PBO
    and the multiple-testing corrections beside it). It is NOT the per-cell graduation floor — that
    is ``CalibrationConfig.minimum_cell_n_eff`` (``learn/calibration.py``), a continuous per-cell arm
    gate on a different plane (졸업 = 게이트를 켠다 / 캠페인 = 게이트의 숫자를 정한다). Both were
    once called ``minimum_n_eff``, 200 here and 20 there, which read as a single dial disagreeing
    with itself instead of two contracts that legitimately differ.
    """

    minimum_net_r_lcb: float
    minimum_profit_factor_lcb: float
    minimum_dsr_probability: float
    maximum_pbo: float
    maximum_bh_q: float
    minimum_campaign_n_eff: float
    minimum_calendar_days: int
    minimum_regime_coverage: float
    maximum_drawdown_fraction: float
    maximum_expected_shortfall_r: float
    maximum_drawdown_duration_days: int
    minimum_worst_core_cell_net_r_lcb: float
    require_base_cost_pass: bool = True
    require_stressed_cost_pass: bool = True
    require_outer_fold_direction: bool = True
    require_holdout_direction: bool = True
    version: str = "stage-one-v1"

    def __post_init__(self) -> None:
        numeric = tuple(
            value
            for name, value in asdict(self).items()
            if name not in {
                "minimum_calendar_days",
                "maximum_drawdown_duration_days",
                "require_base_cost_pass",
                "require_stressed_cost_pass",
                "require_outer_fold_direction",
                "require_holdout_direction",
                "version",
            }
        )
        if any(not math.isfinite(value) for value in numeric):
            raise ValueError("acceptance thresholds must be finite")
        if self.minimum_net_r_lcb < 0 or self.minimum_profit_factor_lcb < 1:
            raise ValueError("edge thresholds are invalid")
        for value in (
            self.minimum_dsr_probability,
            self.maximum_pbo,
            self.maximum_bh_q,
            self.minimum_regime_coverage,
            self.maximum_drawdown_fraction,
        ):
            if not 0 <= value <= 1:
                raise ValueError("probability/fraction thresholds must be in [0, 1]")
        if (
            self.minimum_campaign_n_eff <= 0
            or self.minimum_calendar_days <= 0
            or self.maximum_expected_shortfall_r <= 0
            or self.maximum_drawdown_duration_days <= 0
        ):
            raise ValueError("sample and tail thresholds must be positive")
        if not self.version.strip():
            raise ValueError("acceptance spec version must be non-empty")

    @classmethod
    def stage_one_default(cls) -> "AcceptanceSpec":
        return cls(
            minimum_net_r_lcb=0.0,
            minimum_profit_factor_lcb=1.0,
            minimum_dsr_probability=0.95,
            maximum_pbo=0.20,
            maximum_bh_q=0.05,
            minimum_campaign_n_eff=200.0,
            minimum_calendar_days=180,
            minimum_regime_coverage=0.80,
            maximum_drawdown_fraction=0.15,
            maximum_expected_shortfall_r=2.0,
            maximum_drawdown_duration_days=90,
            minimum_worst_core_cell_net_r_lcb=0.0,
        )

    @property
    def digest(self) -> str:
        encoded = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class AcceptanceMetrics:
    net_r_lcb: float
    profit_factor_lcb: float
    dsr_probability: float
    pbo: float
    bh_q: float
    n_eff: float
    calendar_days: int
    regime_coverage: float
    max_drawdown_fraction: float
    expected_shortfall_r: float
    max_drawdown_duration_days: int
    worst_core_cell_net_r_lcb: float
    base_cost_passed: bool
    stressed_cost_passed: bool
    outer_fold_direction_consistent: bool
    holdout_direction_consistent: bool
    reported_capacity_notional: float
    reported_fill_rate: float

    _BOOL_FIELDS = frozenset(
        {
            "base_cost_passed",
            "stressed_cost_passed",
            "outer_fold_direction_consistent",
            "holdout_direction_consistent",
        }
    )
    _INT_FIELDS = frozenset({"calendar_days", "max_drawdown_duration_days"})

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            problem = metric_value_problem(name, value)
            if problem is not None:
                raise ValueError(problem)


#: 값 검증의 SSOT — :class:`AcceptanceMetrics` 생성자와 부분 평가가 **같은 함수**를 부른다.
#: 두 경로가 다른 규칙을 가지면 부분 평가만 NaN·범위 밖 값을 조용히 통과시킨다(2026-09-08
#: 검수 S3 #11: NaN 은 모든 비교가 False 라 "게이트 통과"로 읽힌다).
_PROBABILITY_FIELDS = frozenset(
    {
        "dsr_probability",
        "pbo",
        "bh_q",
        "regime_coverage",
        "max_drawdown_fraction",
        "reported_fill_rate",
    }
)
_NON_NEGATIVE_FIELDS = frozenset(
    {
        "n_eff",
        "reported_capacity_notional",
        "expected_shortfall_r",
        "calendar_days",
        "max_drawdown_duration_days",
    }
)


def metric_value_problem(name: str, value: object) -> Optional[str]:
    """Return why ``value`` cannot be this acceptance metric, or ``None`` when it is valid.

    The full-metrics constructor raises on the message; the partial evaluator turns it into an
    ``metric_invalid:<field>`` insufficiency reason. Same rules, one implementation.
    """
    if name in AcceptanceMetrics._BOOL_FIELDS:
        if not isinstance(value, bool):
            return f"{name} must be a bool"
        return None
    if isinstance(value, bool):
        return f"{name} must be numeric, got bool"
    if name in AcceptanceMetrics._INT_FIELDS:
        if not isinstance(value, int):
            return f"{name} must be an int"
    else:
        if not isinstance(value, (int, float)):
            return f"{name} must be numeric"
        if not math.isfinite(value):
            return f"{name} must be finite"
    if name in _PROBABILITY_FIELDS and not 0 <= value <= 1:
        return f"{name} must be in [0, 1]"
    if name in _NON_NEGATIVE_FIELDS and value < 0:
        if name == "expected_shortfall_r":
            return "expected_shortfall_r is a loss magnitude and must be >= 0"
        return f"{name} must be non-negative"
    return None


@dataclass(frozen=True)
class AcceptanceResult:
    disposition: AcceptanceDisposition
    reasons: Tuple[str, ...]
    spec_digest: str


@dataclass(frozen=True)
class _Gate:
    """One acceptance comparison — the declared table both evaluators read (SSOT).

    ``metric_field`` is the :class:`AcceptanceMetrics` attribute the gate consumes; a partial
    evaluation therefore knows exactly WHICH inputs a gate needs and can skip the gates whose
    inputs the caller could not produce, instead of feeding them a fabricated pass value.
    """

    metric_field: str
    spec_field: Optional[str]
    operator: str
    token: str
    #: True = "the sample cannot support a verdict" bucket (short-circuits to INCONCLUSIVE).
    insufficiency: bool

    def failed_for(self, spec: "AcceptanceSpec", value: object) -> bool:
        """The single comparison — both the full and the partial evaluator call THIS."""
        if self.operator == "not_positive":
            return value <= 0  # type: ignore[operator]
        threshold = getattr(spec, self.spec_field)  # type: ignore[arg-type]
        if self.operator == "required_flag":
            return bool(threshold) and not bool(value)
        if self.operator == "lt":
            return value < threshold  # type: ignore[operator]
        if self.operator == "le":
            return value <= threshold  # type: ignore[operator]
        if self.operator == "gt":
            return value > threshold  # type: ignore[operator]
        raise ValueError(f"unknown acceptance operator {self.operator!r}")

    def failed(self, spec: "AcceptanceSpec", metrics: "AcceptanceMetrics") -> bool:
        return self.failed_for(spec, getattr(metrics, self.metric_field))


#: Evaluation order is part of the contract: the INCONCLUSIVE reason tuple is
#: ``insufficient + rejected`` in this order (locked by
#: ``tests/auto_trade/research/learn/test_acceptance_trials_pit.py``).
ACCEPTANCE_GATES: Tuple[_Gate, ...] = (
    _Gate("n_eff", "minimum_campaign_n_eff", "lt", "n_eff", True),
    _Gate("calendar_days", "minimum_calendar_days", "lt", "calendar_days", True),
    _Gate("regime_coverage", "minimum_regime_coverage", "lt", "regime_coverage", True),
    _Gate(
        "reported_capacity_notional", None, "not_positive", "capacity_not_reported", True
    ),
    _Gate("reported_fill_rate", None, "not_positive", "fill_rate_not_reported", True),
    _Gate("net_r_lcb", "minimum_net_r_lcb", "le", "net_r_lcb", False),
    _Gate("profit_factor_lcb", "minimum_profit_factor_lcb", "le", "profit_factor_lcb", False),
    _Gate("dsr_probability", "minimum_dsr_probability", "lt", "dsr_probability", False),
    _Gate("pbo", "maximum_pbo", "gt", "pbo", False),
    _Gate("bh_q", "maximum_bh_q", "gt", "bh_q", False),
    _Gate("max_drawdown_fraction", "maximum_drawdown_fraction", "gt", "max_drawdown", False),
    _Gate(
        "expected_shortfall_r",
        "maximum_expected_shortfall_r",
        "gt",
        "expected_shortfall",
        False,
    ),
    _Gate(
        "max_drawdown_duration_days",
        "maximum_drawdown_duration_days",
        "gt",
        "drawdown_duration",
        False,
    ),
    _Gate(
        "worst_core_cell_net_r_lcb",
        "minimum_worst_core_cell_net_r_lcb",
        "lt",
        "worst_core_cell",
        False,
    ),
    _Gate("base_cost_passed", "require_base_cost_pass", "required_flag", "base_cost", False),
    _Gate(
        "stressed_cost_passed",
        "require_stressed_cost_pass",
        "required_flag",
        "stressed_cost",
        False,
    ),
    _Gate(
        "outer_fold_direction_consistent",
        "require_outer_fold_direction",
        "required_flag",
        "outer_fold_direction",
        False,
    ),
    _Gate(
        "holdout_direction_consistent",
        "require_holdout_direction",
        "required_flag",
        "holdout_direction",
        False,
    ),
)

#: Reason prefix for a gate whose INPUT has no producer at all. It is neither a pass nor a
#: reject — the campaign simply cannot be judged on that axis yet, so it lands in the
#: insufficiency bucket and the disposition is INCONCLUSIVE.
NOT_PRODUCED_PREFIX = "metric_not_produced"

#: Reason prefix for a produced value that is not a usable value on that axis (NaN, out of range,
#: wrong type). It is neither a pass nor a reject: a comparison against an unusable number is not
#: evidence, so it joins the insufficiency bucket and the disposition is INCONCLUSIVE. Silence
#: here is the dangerous option — every comparison against NaN is False, which reads as "passed".
INVALID_METRIC_PREFIX = "metric_invalid"


def _dispose(
    spec: AcceptanceSpec, insufficient: Sequence[str], rejected: Sequence[str]
) -> AcceptanceResult:
    # Insufficient evidence short-circuits rejection: metric verdicts computed on an
    # undersized/uncovered sample are not meaningful, so they cannot produce a terminal
    # REJECT — the campaign stays INCONCLUSIVE (failing metrics kept as context reasons).
    if insufficient:
        disposition = AcceptanceDisposition.INCONCLUSIVE
        reasons = tuple(list(insufficient) + list(rejected))
    elif rejected:
        disposition = AcceptanceDisposition.REJECT
        reasons = tuple(rejected)
    else:
        disposition = AcceptanceDisposition.ACCEPT
        reasons = ()
    return AcceptanceResult(disposition, reasons, spec.digest)


def evaluate_acceptance(
    spec: AcceptanceSpec,
    metrics: AcceptanceMetrics,
) -> AcceptanceResult:
    insufficient = [
        gate.token
        for gate in ACCEPTANCE_GATES
        if gate.insufficiency and gate.failed(spec, metrics)
    ]
    rejected = [
        gate.token
        for gate in ACCEPTANCE_GATES
        if not gate.insufficiency and gate.failed(spec, metrics)
    ]
    return _dispose(spec, insufficient, rejected)


# S18 is an absolute account-growth contract, separate from the PF/net-R gates.
GROWTH_STAGE_ALPHA = 0.0125


@dataclass(frozen=True)
class GrowthEvaluationSpec:
    """Predeclared KST [start, end) window and reproducible statistical choices.

    ``data_identity`` is universe_data_identity (content, not dataset name).
    The caller owns the campaign-wide look sequence; freezing k here prevents
    changing it on a retry, but is not a durable global look-counter service.
    """

    candidate_id: str
    policy_digest: str
    code_digest: str
    data_identity: str
    campaign_id: str
    trial_id: str
    window_start: date
    window_end: date
    look_index: int
    seed: int
    resamples: int = 10_000
    daily_block_length: Optional[int] = None
    monthly_block_length: Optional[int] = None

    def __post_init__(self) -> None:
        for name in ("candidate_id", "policy_digest", "code_digest", "data_identity", "campaign_id", "trial_id"):
            value = getattr(self, name)
            if type(value) is not str or not value.strip() or value != value.strip():
                raise ValueError(f"{name} must be nonempty canonical text")
        if type(self.window_start) is not date or type(self.window_end) is not date or self.window_end <= self.window_start:
            raise ValueError("window must be a nonempty KST date interval")
        for name in ("look_index", "resamples", "daily_block_length", "monthly_block_length"):
            value = getattr(self, name)
            if value is None and name.endswith("block_length"):
                continue
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if self.alpha == 0:
            raise ValueError("look_index exceeds floating point alpha resolution")

    @property
    def alpha(self) -> float:
        # Sequential division avoids converting a possibly enormous k*(k+1).
        try:
            return GROWTH_STAGE_ALPHA / self.look_index / (self.look_index + 1)
        except OverflowError:
            return 0.0

    def as_document(self) -> dict[str, object]:
        return {**asdict(self), "window_start": self.window_start.isoformat(),
                "window_end": self.window_end.isoformat(), "contract": "s18-growth-v1"}

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.as_document(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class GrowthEvidence:
    """All calendar days, including unknown values and terminal bankruptcy.

    The replay adapter copies measured log returns without filling or rounding.
    Its metadata must describe the actual run, not be relabelled to fit a spec.
    """

    candidate_id: str
    policy_digest: str
    code_digest: str
    data_identity: str
    days: Tuple[Tuple[date, Optional[float]], ...]
    problems: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "days", tuple(tuple(row) for row in self.days))
        object.__setattr__(self, "problems", tuple(self.problems))


@dataclass(frozen=True)
class GrowthStageResult:
    stage: str
    disposition: AcceptanceDisposition
    reasons: Tuple[str, ...]
    log_threshold: float
    log_interval: Optional[BootstrapInterval] = None
    # CP is an IID-binomial reference, not by itself a dependence-safe certificate.
    iid_hit_rate_lower_bound: Optional[float] = None
    hit_rate_interval: Optional[BootstrapInterval] = None
    hits: Optional[int] = None

    def as_document(self) -> dict[str, object]:
        return {"stage": self.stage, "disposition": self.disposition.value,
                "reasons": list(self.reasons), "log_threshold": self.log_threshold,
                "log_interval": self.log_interval.as_document() if self.log_interval else None,
                "iid_hit_rate_lower_bound": self.iid_hit_rate_lower_bound,
                "hit_rate_interval": self.hit_rate_interval.as_document() if self.hit_rate_interval else None,
                "hits": self.hits}


@dataclass(frozen=True)
class GrowthEvaluation:
    spec: GrowthEvaluationSpec
    stages: Tuple[GrowthStageResult, ...]
    holdout_access: Optional[HoldoutAccess] = None
    # Explicit bounded handoff: existing ledger seals exact content, not overlaps
    # across different content digests or the global sequence of repeated looks.
    unresolved: Tuple[str, ...] = ("holdout_not_bound", "look_sequence_not_attested", "physical_window_overlap_not_attested")

    def as_document(self) -> dict[str, object]:
        access = self.holdout_access
        return {"spec": self.spec.as_document(), "spec_digest": self.spec.digest,
                "alpha": self.spec.alpha, "stages": [row.as_document() for row in self.stages],
                "holdout_access": None if access is None else {
                    **asdict(access), "requested_at": access.requested_at.astimezone(timezone.utc).isoformat()},
                "unresolved": list(self.unresolved),
                "final_disposition": AcceptanceDisposition.INCONCLUSIVE.value}


def binomial_hit_rate_lower_bound(hits: int, n: int, *, alpha: float) -> Optional[float]:
    """Beta^-1(alpha; hits, n-hits+1), inverted without an optional dependency.

    This exact binomial bound assumes independent Bernoulli trials. Temporal
    support is separately checked by the existing circular-block engine.
    """
    if type(n) is not int or type(hits) is not int or not 0 <= hits <= n:
        raise ValueError("hits and n must be integer counts with 0 <= hits <= n")
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not 0 < alpha < 0.5:
        raise ValueError("alpha must be in (0, 0.5)")
    if n == 0:
        return None
    if hits == 0:
        return 0.0
    if hits == n:
        return math.exp(math.log(alpha) / n)
    log_combinations = tuple(math.lgamma(n + 1) - math.lgamma(j + 1) - math.lgamma(n - j + 1) for j in range(hits, n + 1))
    lo, hi = 0.0, 1.0
    for _ in range(64):
        p = (lo + hi) / 2
        terms = tuple(c + j * math.log(p) + (n - j) * math.log1p(-p)
                      for j, c in zip(range(hits, n + 1), log_combinations))
        peak = max(terms)
        log_tail = peak + math.log(math.fsum(math.exp(v - peak) for v in terms))
        if log_tail < math.log(alpha):
            lo = p
        else:
            hi = p
    return lo  # lower bracket, so numerical error cannot round the bound upwards


def _growth_interval(values: Sequence[float], spec: GrowthEvaluationSpec, block_length: Optional[int]) -> BootstrapInterval:
    return circular_block_ci(values, lambda sample: math.fsum(sample) / len(sample),
                             scalars=values, alpha=spec.alpha, resamples=spec.resamples,
                             seed=spec.seed, block_length=block_length)


def _growth_support(interval: BootstrapInterval) -> Tuple[str, ...]:
    if not interval.resolution_sufficient:
        return ("insufficient_effective_support",)
    if interval.degenerate or interval.lower is None:
        return ("degenerate_bootstrap",)
    if interval.resamples_used * interval.alpha < 1:
        return ("insufficient_bootstrap_tail_resolution",)
    return ()


def _growth_stage(stage: str, threshold: float, interval: Optional[BootstrapInterval], problems: Sequence[str],
                  *, hit_interval: Optional[BootstrapInterval] = None, hits: Optional[int] = None,
                  hit_lower: Optional[float] = None) -> GrowthStageResult:
    reasons = list(problems)
    if interval is not None:
        reasons.extend(_growth_support(interval))
    if hit_interval is not None:
        reasons.extend(f"hit_rate:{r}" for r in _growth_support(hit_interval))
    if reasons:
        disposition = AcceptanceDisposition.INCONCLUSIVE
    elif interval is None:
        disposition = AcceptanceDisposition.INCONCLUSIVE
        reasons.append("metric_not_produced")
    elif interval.lower < threshold:
        disposition = AcceptanceDisposition.REJECT
        reasons.append("log_growth_lower_bound_below_target")
    elif stage == "M4" and (hit_lower is None or hit_interval is None or min(hit_lower, hit_interval.lower) < 0.95):
        disposition = AcceptanceDisposition.REJECT
        reasons.append("hit_rate_lower_bound_below_95_percent")
    else:
        disposition = AcceptanceDisposition.ACCEPT
    return GrowthStageResult(stage, disposition, tuple(dict.fromkeys(reasons)), threshold, interval, hit_lower, hit_interval, hits)


def evaluate_growth_evidence(spec: GrowthEvaluationSpec, evidence: GrowthEvidence) -> GrowthEvaluation:
    """Conditional statistical verdicts; this pure function does not spend a holdout.

    A stage ACCEPT is conditional evidence, never final campaign promotion. See
    ``unresolved`` and the explicit seal-before-load wrapper below.
    """
    # Match the producer's log(W_d / W_prev) at exactly 1.10/1.20.
    # log1p(.20) can be one ulp higher than log(1.20), losing exact hits.
    thresholds = (("M2", math.log(1.5)), ("M3", math.log(1.10)), ("M4", math.log(1.20)))
    problems = list(evidence.problems)
    for name in ("candidate_id", "policy_digest", "code_digest", "data_identity"):
        if getattr(spec, name) != getattr(evidence, name):
            problems.append(f"lineage_mismatch:{name}")
    expected_days = tuple(spec.window_start + timedelta(days=i) for i in range((spec.window_end - spec.window_start).days))
    if any(len(row) != 2 for row in evidence.days):
        problems.append("malformed_daily_row")
    elif tuple(row[0] for row in evidence.days) != expected_days or any(type(row[0]) is not date for row in evidence.days):
        problems.append("incomplete_or_unordered_calendar_window")
    values = tuple(row[1] for row in evidence.days if len(row) == 2)
    bankrupt = any(type(v) in (int, float) and v == -math.inf for v in values)
    if any(type(v) not in (int, float) or (not math.isfinite(v) and v != -math.inf) for v in values):
        problems.append("missing_or_invalid_daily_log_return")
    if problems:
        return GrowthEvaluation(spec, tuple(_growth_stage(s, t, None, problems + (["bankruptcy_terminal"] if bankrupt else [])) for s, t in thresholds))
    if bankrupt:
        return GrowthEvaluation(spec, tuple(GrowthStageResult(s, AcceptanceDisposition.REJECT, ("bankruptcy_terminal",), t) for s, t in thresholds))
    if spec.alpha * spec.resamples < 1:
        return GrowthEvaluation(spec, tuple(_growth_stage(s, t, None, ("insufficient_bootstrap_tail_resolution",)) for s, t in thresholds))
    daily = _growth_interval(values, spec, spec.daily_block_length)
    # Do not silently discard partial boundary months or scale 30 daily means.
    monthly_problem = () if spec.window_start.day == 1 and spec.window_end.day == 1 else ("partial_calendar_month",)
    monthly = None
    if not monthly_problem:
        groups: dict[Tuple[int, int], list[float]] = {}
        for day, value in evidence.days:
            groups.setdefault((day.year, day.month), []).append(value)
        monthly = _growth_interval(tuple(math.fsum(group) for group in groups.values()), spec, spec.monthly_block_length)
    indicators = tuple(float(v >= thresholds[2][1]) for v in values)
    hits = int(sum(indicators))
    hit_interval = _growth_interval(indicators, spec, spec.daily_block_length)
    hit_lower = binomial_hit_rate_lower_bound(hits, len(values), alpha=spec.alpha)
    stages = (_growth_stage("M2", thresholds[0][1], monthly, monthly_problem),
              _growth_stage("M3", thresholds[1][1], daily, ()),
              _growth_stage("M4", thresholds[2][1], daily, (), hit_interval=hit_interval, hits=hits, hit_lower=hit_lower))
    return GrowthEvaluation(spec, stages)


class GrowthTrialLedger(Protocol):
    def register_campaign(self, campaign: Campaign) -> Campaign: ...

    def open_final_holdout(self, trial: TrialRecord, *, requested_at: datetime, reason: str, data_identity: str) -> HoldoutAccess: ...


def evaluate_growth_holdout(spec: GrowthEvaluationSpec, *, campaign: Campaign, trial: TrialRecord,
                            ledger: GrowthTrialLedger, load_evidence: Callable[[], GrowthEvidence],
                            requested_at: datetime) -> GrowthEvaluation:
    """Seal exact dataset content and frozen trial BEFORE calling the loader.

    A failed loader leaves the window spent. Exact retries reuse its first seal;
    changing candidate, k, policy, seed, window or bootstrap choices conflicts.
    Refusals propagate and the loader is never invoked on a binding failure.
    """
    if (campaign.campaign_id != spec.campaign_id or campaign.acceptance_spec_digest != spec.digest
            or trial.campaign_id != spec.campaign_id or trial.trial_id != spec.trial_id
            or trial.hypothesis != f"s18:{spec.digest}" or trial.code_digest != spec.code_digest
            or trial.config_digest != spec.policy_digest or trial.data_digest != spec.data_identity
            or trial.mode != "final_holdout"):
        raise ValueError("S18 campaign/trial/spec lineage mismatch")
    end = datetime.combine(spec.window_end, time(), tzinfo=timezone(timedelta(hours=9)))
    if (not isinstance(requested_at, datetime) or requested_at.tzinfo is None
            or requested_at.utcoffset() is None or requested_at < end
            or not campaign.registered_at <= trial.created_at <= requested_at):
        raise ValueError("S18 requires ordered aware registration/trial/access clocks and a completed window")
    stored_campaign = ledger.register_campaign(campaign)
    if not stored_campaign.registered_at <= trial.created_at <= requested_at:
        raise ValueError("S18 stored registration clock is after trial/access")
    access = ledger.open_final_holdout(trial, requested_at=requested_at, reason=f"s18:{spec.digest}", data_identity=spec.data_identity)
    if not max(end, stored_campaign.registered_at, trial.created_at) <= access.requested_at <= requested_at:
        raise ValueError("S18 stored holdout clock precedes window/trial or exceeds current access clock")
    result = evaluate_growth_evidence(spec, load_evidence())
    return GrowthEvaluation(spec, result.stages, access, tuple(r for r in result.unresolved if r != "holdout_not_bound"))


def evaluate_partial_acceptance(
    spec: AcceptanceSpec,
    produced: Mapping[str, object],
    *,
    unproduced: Sequence[str],
) -> AcceptanceResult:
    """Judge ONLY the gates whose inputs a producer actually computed.

    Why this exists (§3-O③, S05): a replay run produces a handful of the spec's inputs and has
    no producer at all for the rest (DSR / PBO / BH-q / cost stress / fold direction / capacity /
    fill rate). Handing :func:`evaluate_acceptance` a fabricated value for those would print a
    verdict that the evidence does not support — an ACCEPT bought with numbers nobody measured, or
    a REJECT stamped by a placeholder. So the un-produced axes are named, not guessed: each lands
    in the insufficiency bucket as ``metric_not_produced:<field>``, which the SAME short-circuit
    turns into INCONCLUSIVE. The produced axes are still judged by the SAME gate table, so a
    genuinely failing measured metric is still reported (as context, never as a terminal REJECT
    while evidence is missing).

    ``produced`` = metric field name -> value, for the fields this caller measured. A produced
    value that is not usable on its axis (NaN, out of range, wrong type — same rules as the
    constructor, :func:`metric_value_problem`) is reported as ``metric_invalid:<field>`` and its
    gate is skipped: an unusable number is not a pass.
    ``unproduced`` = metric field names with no producer. Every :class:`AcceptanceMetrics` field
    consumed by the gate table must appear in exactly one of the two (a field in neither is a
    silent hole and is refused).
    """
    consumed = {gate.metric_field for gate in ACCEPTANCE_GATES}
    missing_names = sorted(set(unproduced))
    produced_names = set(produced)
    overlap = sorted(produced_names & set(missing_names))
    if overlap:
        raise ValueError(f"fields declared both produced and unproduced: {overlap}")
    unknown = sorted((produced_names | set(missing_names)) - consumed)
    if unknown:
        raise ValueError(f"fields are not acceptance inputs: {unknown}")
    uncovered = sorted(consumed - produced_names - set(missing_names))
    if uncovered:
        raise ValueError(f"acceptance inputs neither produced nor declared missing: {uncovered}")

    blocked = {gate.metric_field for gate in ACCEPTANCE_GATES} & set(missing_names)
    # A produced value still has to BE a value on that axis. The full constructor enforces this
    # (:func:`metric_value_problem`); the partial path used to skip it, so a NaN produced by a
    # future caller made every comparison False = a silent pass (2026-09-08 review S3 #11).
    invalid = sorted(
        name
        for name in produced_names
        if metric_value_problem(name, produced[name]) is not None
    )
    blocked = blocked | set(invalid)
    insufficient = [f"{NOT_PRODUCED_PREFIX}:{name}" for name in missing_names]
    insufficient.extend(f"{INVALID_METRIC_PREFIX}:{name}" for name in invalid)
    rejected = []
    for gate in ACCEPTANCE_GATES:
        if gate.metric_field in blocked:
            continue
        if not gate.failed_for(spec, produced[gate.metric_field]):
            continue
        if gate.insufficiency:
            insufficient.append(gate.token)
        else:
            rejected.append(gate.token)
    return _dispose(spec, insufficient, rejected)

