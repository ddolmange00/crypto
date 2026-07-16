"""Immutable risk context, reservation, and approval models."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.strategy.models import Side


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _finite(value: float, name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


def _positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class RiskLimits:
    max_trade_risk_fraction: float = 0.02
    max_portfolio_heat_fraction: float = 0.06
    max_cluster_heat_fraction: float = 0.04
    max_total_margin_fraction: float = 0.50
    max_symbol_notional_fraction: float = 2.0
    max_leverage: int = 10
    liquidation_buffer_fraction: float = 0.01
    edge_risk_slope: float = 0.01
    max_daily_loss_fraction: float = 0.05
    max_drawdown_fraction: float = 0.15
    max_portfolio_age_seconds: float = 10.0

    def __post_init__(self) -> None:
        unit_fields = (
            "max_trade_risk_fraction",
            "max_portfolio_heat_fraction",
            "max_cluster_heat_fraction",
            "max_total_margin_fraction",
            "liquidation_buffer_fraction",
            "max_daily_loss_fraction",
            "max_drawdown_fraction",
        )
        for name in unit_fields:
            value = getattr(self, name)
            if not math.isfinite(value) or not 0 < value <= 1:
                raise ValueError(f"{name} must be finite and in (0, 1]")
        for name in ("max_symbol_notional_fraction", "edge_risk_slope"):
            _positive(getattr(self, name), name)
        if self.max_leverage < 1:
            raise ValueError("max_leverage must be positive")
        _positive(self.max_portfolio_age_seconds, "max_portfolio_age_seconds")
        if self.max_trade_risk_fraction > self.max_portfolio_heat_fraction:
            raise ValueError("per-trade risk cannot exceed portfolio heat cap")
        if self.max_trade_risk_fraction > self.max_cluster_heat_fraction:
            raise ValueError("per-trade risk cannot exceed cluster heat cap")


@dataclass(frozen=True)
class PositionRisk:
    position_id: str
    symbol: str
    side: Side
    quantity: float
    entry_price: float
    mark_price: float
    stop_price: Optional[float]
    leverage: int
    correlation_cluster: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "position_id", _text(self.position_id, "position_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(
            self,
            "correlation_cluster",
            _text(self.correlation_cluster, "correlation_cluster"),
        )
        for name in ("quantity", "entry_price", "mark_price"):
            _positive(getattr(self, name), name)
        if self.leverage < 1:
            raise ValueError("position leverage must be positive")
        if self.stop_price is not None:
            _positive(self.stop_price, "stop_price")
            if self.side is Side.LONG and self.stop_price >= self.mark_price:
                raise ValueError("long stop must be below mark")
            if self.side is Side.SHORT and self.stop_price <= self.mark_price:
                raise ValueError("short stop must be above mark")

    @property
    def risk_cash(self) -> Optional[float]:
        if self.stop_price is None:
            return None
        return self.quantity * abs(self.mark_price - self.stop_price)

    @property
    def initial_margin(self) -> float:
        return self.quantity * self.mark_price / self.leverage


class ReservationState(str, Enum):
    RESERVED = "reserved"
    PARTIALLY_CONSUMED = "partially_consumed"
    CONSUMED = "consumed"
    RELEASE_PENDING = "release_pending"
    RELEASED = "released"
    UNKNOWN_RECONCILE = "unknown_reconcile"


@dataclass(frozen=True)
class RiskReservation:
    reservation_id: str
    group_id: str
    intent_id: str
    intent_payload_digest: str
    portfolio_version: int
    version: int
    symbol: str
    side: Side
    correlation_cluster: str
    risk_cash: float
    notional: float
    initial_margin: float
    state: ReservationState
    created_at: datetime
    expires_at: datetime
    allocation_frac: float = 1.0
    group_risk_cap_cash: Optional[float] = None
    portfolio_risk_cap_cash: Optional[float] = None
    cluster_risk_cap_cash: Optional[float] = None
    portfolio_margin_cap_cash: Optional[float] = None

    def __post_init__(self) -> None:
        for name in (
            "reservation_id",
            "group_id",
            "intent_id",
            "intent_payload_digest",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(
            self,
            "correlation_cluster",
            _text(self.correlation_cluster, "correlation_cluster"),
        )
        if self.portfolio_version < 0:
            raise ValueError("portfolio_version must be non-negative")
        if self.version < 1:
            raise ValueError("reservation version must be positive")
        for name in ("risk_cash", "notional", "initial_margin"):
            _positive(getattr(self, name), name)
        if not math.isfinite(self.allocation_frac) or not 0 < self.allocation_frac <= 1:
            raise ValueError("allocation_frac must be finite and in (0, 1]")
        group_cap = (
            self.risk_cash
            if self.group_risk_cap_cash is None
            else self.group_risk_cap_cash
        )
        _positive(group_cap, "group_risk_cap_cash")
        if self.risk_cash > group_cap + 1e-12:
            raise ValueError("reservation risk cannot exceed group risk cap")
        object.__setattr__(self, "group_risk_cap_cash", group_cap)
        portfolio_cap = (
            self.risk_cash
            if self.portfolio_risk_cap_cash is None
            else self.portfolio_risk_cap_cash
        )
        cluster_cap = (
            self.risk_cash
            if self.cluster_risk_cap_cash is None
            else self.cluster_risk_cap_cash
        )
        margin_cap = (
            self.initial_margin
            if self.portfolio_margin_cap_cash is None
            else self.portfolio_margin_cap_cash
        )
        for value, name in (
            (portfolio_cap, "portfolio_risk_cap_cash"),
            (cluster_cap, "cluster_risk_cap_cash"),
            (margin_cap, "portfolio_margin_cap_cash"),
        ):
            _positive(value, name)
        if self.risk_cash > portfolio_cap + 1e-12:
            raise ValueError("reservation risk cannot exceed portfolio risk cap")
        if self.risk_cash > cluster_cap + 1e-12:
            raise ValueError("reservation risk cannot exceed cluster risk cap")
        if self.initial_margin > margin_cap + 1e-12:
            raise ValueError("reservation margin cannot exceed portfolio margin cap")
        object.__setattr__(self, "portfolio_risk_cap_cash", portfolio_cap)
        object.__setattr__(self, "cluster_risk_cap_cash", cluster_cap)
        object.__setattr__(self, "portfolio_margin_cap_cash", margin_cap)
        _aware(self.created_at, "created_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.created_at:
            raise ValueError("reservation expiry must follow creation")


@dataclass(frozen=True)
class PortfolioRiskSnapshot:
    version: int
    as_of: datetime
    equity: float
    available_balance: float
    daily_pnl: float
    drawdown_fraction: float
    positions: Tuple[PositionRisk, ...]
    reservations: Tuple[RiskReservation, ...]
    kill_entries: bool
    kill_epoch: int
    allowed_symbols: frozenset[str]
    bracket_version: str
    health_version: str
    correlation_clusters: Mapping[str, str]
    protection_debt_quantity: float = 0.0

    def __post_init__(self) -> None:
        if self.version < 0:
            raise ValueError("portfolio version must be non-negative")
        if self.kill_epoch < 0:
            raise ValueError("kill_epoch must be non-negative")
        _aware(self.as_of, "as_of")
        _positive(self.equity, "equity")
        _finite(self.available_balance, "available_balance")
        _finite(self.daily_pnl, "daily_pnl")
        if self.available_balance < 0 or self.available_balance > self.equity:
            raise ValueError("available_balance must be in [0, equity]")
        if not math.isfinite(self.drawdown_fraction) or not 0 <= self.drawdown_fraction <= 1:
            raise ValueError("drawdown_fraction must be in [0, 1]")
        if (
            not math.isfinite(self.protection_debt_quantity)
            or self.protection_debt_quantity < 0
        ):
            raise ValueError("protection debt must be finite and non-negative")
        positions = tuple(self.positions)
        reservations = tuple(self.reservations)
        if len({item.position_id for item in positions}) != len(positions):
            raise ValueError("duplicate position id")
        if len({item.reservation_id for item in reservations}) != len(reservations):
            raise ValueError("duplicate reservation id")
        if any(item.portfolio_version != self.version for item in reservations):
            raise ValueError("reservation portfolio version mismatch")
        symbols = frozenset(_text(value, "allowed symbol").upper() for value in self.allowed_symbols)
        if not symbols:
            raise ValueError("allowed_symbols must be non-empty")
        object.__setattr__(self, "positions", positions)
        object.__setattr__(self, "reservations", reservations)
        object.__setattr__(self, "allowed_symbols", symbols)
        clusters = {
            _text(symbol, "cluster symbol").upper(): _text(cluster, "correlation cluster")
            for symbol, cluster in self.correlation_clusters.items()
        }
        for reservation in reservations:
            expected_cluster = clusters.get(reservation.symbol)
            if expected_cluster is not None and expected_cluster != reservation.correlation_cluster:
                raise ValueError("reservation correlation cluster mismatch")
        object.__setattr__(self, "correlation_clusters", MappingProxyType(clusters))
        object.__setattr__(self, "bracket_version", _text(self.bracket_version, "bracket_version"))
        object.__setattr__(self, "health_version", _text(self.health_version, "health_version"))


@dataclass(frozen=True)
class VenueBracket:
    symbol: str
    version: str
    max_notional: float
    max_leverage: int
    maintenance_margin_rate: float
    maintenance_amount: float
    margin_mode: str
    as_of: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(self, "version", _text(self.version, "version"))
        object.__setattr__(self, "margin_mode", _text(self.margin_mode, "margin_mode"))
        _positive(self.max_notional, "max_notional")
        if self.max_leverage < 1:
            raise ValueError("venue max leverage must be positive")
        if (
            not math.isfinite(self.maintenance_margin_rate)
            or not 0 <= self.maintenance_margin_rate < 1
        ):
            raise ValueError("maintenance_margin_rate must be in [0, 1)")
        if not math.isfinite(self.maintenance_amount) or self.maintenance_amount < 0:
            raise ValueError("maintenance_amount must be finite and non-negative")
        _aware(self.as_of, "as_of")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.as_of:
            raise ValueError("bracket expiry must follow as_of")

    def usable(self, now: datetime, *, version: str, symbol: str) -> bool:
        _aware(now, "now")
        return (
            self.margin_mode == "isolated"
            and self.version == version
            and self.symbol == symbol.upper()
            and self.as_of <= now <= self.expires_at
        )


@dataclass(frozen=True)
class RiskApproval:
    approval_id: str
    intent_id: str
    intent_payload_digest: str
    portfolio_version: int
    kill_epoch: int
    bracket_version: str
    health_version: str
    reservation_id: str
    reservation_version: int
    edge_digest: str
    feasibility_digest: str
    symbol: str
    side: Side
    leg_id: str
    approved_entry_price: float
    stop_price: float
    quantity: float
    notional: float
    risk_cash: float
    leverage: int
    initial_margin: float
    constraint_bindings: Tuple[str, ...]
    issued_at: datetime
    expires_at: datetime
    policy_version: str

    def __post_init__(self) -> None:
        for name in (
            "approval_id",
            "intent_id",
            "intent_payload_digest",
            "bracket_version",
            "health_version",
            "reservation_id",
            "edge_digest",
            "feasibility_digest",
            "leg_id",
            "policy_version",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if (
            self.portfolio_version < 0
            or self.kill_epoch < 0
            or self.reservation_version < 1
            or self.leverage < 1
        ):
            raise ValueError("approval versions and leverage must be valid")
        for name in (
            "approved_entry_price",
            "stop_price",
            "quantity",
            "notional",
            "risk_cash",
            "initial_margin",
        ):
            _positive(getattr(self, name), name)
        if self.side is Side.LONG and self.stop_price >= self.approved_entry_price:
            raise ValueError("long approval stop must be below entry")
        if self.side is Side.SHORT and self.stop_price <= self.approved_entry_price:
            raise ValueError("short approval stop must be above entry")
        if not math.isclose(
            self.notional, self.quantity * self.approved_entry_price, rel_tol=1e-9
        ):
            raise ValueError("approval notional is inconsistent")
        if not math.isclose(
            self.risk_cash,
            self.quantity * abs(self.approved_entry_price - self.stop_price),
            rel_tol=1e-9,
        ):
            raise ValueError("approval risk cash is inconsistent")
        if not math.isclose(
            self.initial_margin, self.notional / self.leverage, rel_tol=1e-9
        ):
            raise ValueError("approval margin is inconsistent")
        bindings = tuple(_text(value, "constraint binding") for value in self.constraint_bindings)
        if not bindings:
            raise ValueError("approval requires at least one binding constraint")
        object.__setattr__(self, "constraint_bindings", bindings)
        _aware(self.issued_at, "issued_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.issued_at:
            raise ValueError("approval expiry must follow issuance")


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reasons: Tuple[str, ...]
    approval: Optional[RiskApproval] = None
    reservation: Optional[RiskReservation] = None

    def __post_init__(self) -> None:
        reasons = tuple(_text(value, "risk reason") for value in self.reasons)
        object.__setattr__(self, "reasons", reasons)
        if self.allowed:
            if self.approval is None or self.reservation is None:
                raise ValueError("allowed decision requires approval and reservation")
            if reasons:
                raise ValueError("allowed decision cannot carry denial reasons")
        elif self.approval is not None or self.reservation is not None or not reasons:
            raise ValueError("denied decision requires reasons and no approval")


__all__ = [
    "PortfolioRiskSnapshot",
    "PositionRisk",
    "ReservationState",
    "RiskApproval",
    "RiskDecision",
    "RiskLimits",
    "RiskReservation",
    "VenueBracket",
]
