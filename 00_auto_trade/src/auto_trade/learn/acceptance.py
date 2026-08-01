"""Frozen campaign acceptance contract and deterministic disposition."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Tuple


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
            if name in self._BOOL_FIELDS:
                if not isinstance(value, bool):
                    raise ValueError(f"{name} must be a bool")
                continue
            if isinstance(value, bool):
                raise ValueError(f"{name} must be numeric, got bool")
            if name in self._INT_FIELDS:
                if not isinstance(value, int):
                    raise ValueError(f"{name} must be an int")
                continue
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if self.calendar_days < 0 or self.max_drawdown_duration_days < 0:
            raise ValueError("duration metrics must be non-negative")
        for name in ("dsr_probability", "pbo", "bh_q", "regime_coverage", "max_drawdown_fraction", "reported_fill_rate"):
            value = getattr(self, name)
            if not 0 <= value <= 1:
                raise ValueError(f"{name} must be in [0, 1]")
        if self.expected_shortfall_r < 0:
            raise ValueError("expected_shortfall_r is a loss magnitude and must be >= 0")
        if self.n_eff < 0 or self.reported_capacity_notional < 0:
            raise ValueError("sample size and capacity must be non-negative")


@dataclass(frozen=True)
class AcceptanceResult:
    disposition: AcceptanceDisposition
    reasons: Tuple[str, ...]
    spec_digest: str


def evaluate_acceptance(
    spec: AcceptanceSpec,
    metrics: AcceptanceMetrics,
) -> AcceptanceResult:
    insufficient = []
    rejected = []
    if metrics.n_eff < spec.minimum_campaign_n_eff:
        insufficient.append("n_eff")
    if metrics.calendar_days < spec.minimum_calendar_days:
        insufficient.append("calendar_days")
    if metrics.regime_coverage < spec.minimum_regime_coverage:
        insufficient.append("regime_coverage")
    if metrics.reported_capacity_notional <= 0:
        insufficient.append("capacity_not_reported")
    if metrics.reported_fill_rate <= 0:
        insufficient.append("fill_rate_not_reported")

    if metrics.net_r_lcb <= spec.minimum_net_r_lcb:
        rejected.append("net_r_lcb")
    if metrics.profit_factor_lcb <= spec.minimum_profit_factor_lcb:
        rejected.append("profit_factor_lcb")
    if metrics.dsr_probability < spec.minimum_dsr_probability:
        rejected.append("dsr_probability")
    if metrics.pbo > spec.maximum_pbo:
        rejected.append("pbo")
    if metrics.bh_q > spec.maximum_bh_q:
        rejected.append("bh_q")
    if metrics.max_drawdown_fraction > spec.maximum_drawdown_fraction:
        rejected.append("max_drawdown")
    if metrics.expected_shortfall_r > spec.maximum_expected_shortfall_r:
        rejected.append("expected_shortfall")
    if metrics.max_drawdown_duration_days > spec.maximum_drawdown_duration_days:
        rejected.append("drawdown_duration")
    if metrics.worst_core_cell_net_r_lcb < spec.minimum_worst_core_cell_net_r_lcb:
        rejected.append("worst_core_cell")
    if spec.require_base_cost_pass and not metrics.base_cost_passed:
        rejected.append("base_cost")
    if spec.require_stressed_cost_pass and not metrics.stressed_cost_passed:
        rejected.append("stressed_cost")
    if spec.require_outer_fold_direction and not metrics.outer_fold_direction_consistent:
        rejected.append("outer_fold_direction")
    if spec.require_holdout_direction and not metrics.holdout_direction_consistent:
        rejected.append("holdout_direction")

    # Insufficient evidence short-circuits rejection: metric verdicts computed on an
    # undersized/uncovered sample are not meaningful, so they cannot produce a terminal
    # REJECT — the campaign stays INCONCLUSIVE (failing metrics kept as context reasons).
    if insufficient:
        disposition = AcceptanceDisposition.INCONCLUSIVE
        reasons = tuple(insufficient + rejected)
    elif rejected:
        disposition = AcceptanceDisposition.REJECT
        reasons = tuple(rejected)
    else:
        disposition = AcceptanceDisposition.ACCEPT
        reasons = ()
    return AcceptanceResult(disposition, reasons, spec.digest)

