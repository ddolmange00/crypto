"""Frozen campaign acceptance contract and deterministic disposition."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Mapping, Optional, Sequence, Tuple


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
#: ``tests/auto_trade/learn/test_acceptance_trials_pit.py``).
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

