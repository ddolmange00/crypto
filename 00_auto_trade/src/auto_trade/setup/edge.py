"""Calibrated after-cost edge estimate contract."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from auto_trade.strategies.models import Side


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class CellKey:
    """Reusable calibration identity; reporting axes are intentionally excluded."""

    strategy_id: str
    regime: str
    side: Side
    style: str

    def __post_init__(self) -> None:
        for name in ("strategy_id", "regime", "style"):
            value = getattr(self, name).strip()
            if not value:
                raise ValueError(f"{name} must be non-empty")
            # regime/style are lowercase namespaces; a case variant would
            # silently split one cell's history into two. strategy_id keeps
            # its exact roster casing (weapon ids are case-sensitive).
            if name in ("regime", "style"):
                value = value.lower()
            object.__setattr__(self, name, value)
        if not isinstance(self.side, Side):
            raise ValueError("side must be LONG or SHORT")


@dataclass(frozen=True)
class EdgeEstimate:
    strategy_id: str
    scenario_id: str
    regime: str
    side: Side
    style: str
    graduated: bool
    calibration_band: Optional[str]
    liquidity_state: str
    n_eff: float
    gross_r_mean: float
    cost_r: float
    funding_r: float
    net_r_mean: float
    net_r_lcb: float
    gross_r_lcb: float
    cost_r_tail: float
    capacity_notional: float
    calibrated_at: datetime
    expires_at: datetime
    model_version: str
    provenance: Tuple[str, ...]

    def __post_init__(self) -> None:
        for name in (
            "strategy_id",
            "scenario_id",
            "regime",
            "style",
            "liquidity_state",
            "model_version",
        ):
            value = getattr(self, name).strip()
            if not value:
                raise ValueError(f"{name} must be non-empty")
            object.__setattr__(self, name, value)
        for name in (
            "n_eff",
            "gross_r_mean",
            "cost_r",
            "funding_r",
            "net_r_mean",
            "net_r_lcb",
            "gross_r_lcb",
            "cost_r_tail",
            "capacity_notional",
        ):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"{name} must be finite")
        if self.n_eff < 0:
            raise ValueError("n_eff must be non-negative")
        if not isinstance(self.graduated, bool):
            raise ValueError("graduated must be boolean")
        band = self.calibration_band
        if self.graduated:
            if self.n_eff <= 0:
                raise ValueError("graduated edge requires positive n_eff")
            if band not in {"A", "B", "C"}:
                raise ValueError("graduated edge requires calibration band A, B, or C")
        elif band is not None:
            raise ValueError("ungraduated edge cannot carry a calibration band")
        if (
            self.cost_r < 0
            or self.cost_r_tail < 0
            or self.funding_r < 0
            or self.capacity_notional < 0
        ):
            raise ValueError("cost, funding, and capacity must be non-negative")
        expected_net = self.gross_r_mean - self.cost_r - self.funding_r
        if not math.isclose(self.net_r_mean, expected_net, rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError("edge cost identity is inconsistent")
        if self.net_r_lcb > self.net_r_mean:
            raise ValueError("net_r_lcb cannot exceed net_r_mean")
        expected_lcb = self.gross_r_lcb - self.cost_r_tail - self.funding_r
        if not math.isclose(self.net_r_lcb, expected_lcb, rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError("edge tail-cost LCB identity is inconsistent")
        if self.gross_r_lcb > self.gross_r_mean:
            raise ValueError("gross_r_lcb cannot exceed gross_r_mean")
        _aware(self.calibrated_at, "calibrated_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.calibrated_at:
            raise ValueError("edge expires_at must be after calibrated_at")
        provenance = tuple(value.strip() for value in self.provenance if value.strip())
        if not provenance:
            raise ValueError("edge provenance must be non-empty")
        object.__setattr__(self, "provenance", provenance)

    def fresh_and_matched(
        self,
        now: datetime,
        *,
        strategy_id: str,
        scenario_id: str,
        side: Side,
        style: str,
    ) -> bool:
        _aware(now, "now")
        return (
            self.calibrated_at <= now <= self.expires_at
            and self.strategy_id == strategy_id
            and self.scenario_id == scenario_id
            and self.side is side
            and self.style == style
        )

    @property
    def cell_key(self) -> CellKey:
        return CellKey(
            strategy_id=self.strategy_id,
            regime=self.regime,
            side=self.side,
            style=self.style,
        )

    def economically_selectable(self, execution_cost_tail_r: float) -> bool:
        return (
            self.capacity_notional > 0
            and self.net_lcb_after_execution_cost(execution_cost_tail_r) > 0
        )

    def net_lcb_after_execution_cost(self, execution_cost_tail_r: float) -> float:
        if not math.isfinite(execution_cost_tail_r) or execution_cost_tail_r < 0:
            raise ValueError("execution tail cost must be finite and non-negative")
        return (
            self.gross_r_lcb
            - max(self.cost_r_tail, execution_cost_tail_r)
            - self.funding_r
        )


__all__ = ["CellKey", "EdgeEstimate"]
