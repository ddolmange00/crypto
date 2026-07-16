"""Immutable order payload accepted by the V3 execution boundary."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

from auto_trade.entry.models import EntryIntent
from auto_trade.risk.models import RiskApproval
from auto_trade.strategy.models import Side


class OrderAction(str, Enum):
    ENTRY = "entry"
    ADD = "add"
    REDUCE = "reduce"
    PROTECT = "protect"


class OrderKind(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _payload_fields(
    *,
    approval_id: str,
    reservation_id: str,
    reservation_version: int,
    intent_id: str,
    intent_payload_digest: str,
    decision_id: str,
    scenario_id: str,
    leg_id: str,
    client_order_id: str,
    symbol: str,
    side: Side,
    action: OrderAction,
    order_kind: OrderKind,
    quantity: float,
    reference_price: float,
    limit_price: Optional[float],
    stop_price: float,
    notional: float,
    risk_cash: float,
    leverage: int,
    reduce_only: bool,
    post_only: bool,
    time_in_force: str,
    edge_digest: str,
    feasibility_digest: str,
    portfolio_version: int,
    bracket_version: str,
    health_version: str,
    kill_epoch: int,
    policy_version: str,
    expires_at: datetime,
) -> dict[str, object]:
    return {
        "approval_id": approval_id,
        "reservation_id": reservation_id,
        "reservation_version": reservation_version,
        "intent_id": intent_id,
        "intent_payload_digest": intent_payload_digest,
        "decision_id": decision_id,
        "scenario_id": scenario_id,
        "leg_id": leg_id,
        "client_order_id": client_order_id,
        "symbol": symbol,
        "side": side.value,
        "action": action.value,
        "order_kind": order_kind.value,
        "quantity": quantity,
        "reference_price": reference_price,
        "limit_price": limit_price,
        "stop_price": stop_price,
        "notional": notional,
        "risk_cash": risk_cash,
        "leverage": leverage,
        "reduce_only": reduce_only,
        "post_only": post_only,
        "time_in_force": time_in_force,
        "edge_digest": edge_digest,
        "feasibility_digest": feasibility_digest,
        "portfolio_version": portfolio_version,
        "bracket_version": bracket_version,
        "health_version": health_version,
        "kill_epoch": kill_epoch,
        "policy_version": policy_version,
        "expires_at": expires_at.isoformat(),
    }


def _digest(**fields: object) -> str:
    encoded = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class ApprovedOrder:
    approval_id: str
    reservation_id: str
    reservation_version: int
    intent_id: str
    intent_payload_digest: str
    decision_id: str
    scenario_id: str
    leg_id: str
    client_order_id: str
    symbol: str
    side: Side
    action: OrderAction
    order_kind: OrderKind
    quantity: float
    reference_price: float
    limit_price: Optional[float]
    stop_price: float
    notional: float
    risk_cash: float
    leverage: int
    reduce_only: bool
    post_only: bool
    time_in_force: str
    payload_digest: str
    edge_digest: str
    feasibility_digest: str
    portfolio_version: int
    bracket_version: str
    health_version: str
    kill_epoch: int
    policy_version: str
    expires_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "approval_id",
            "reservation_id",
            "intent_id",
            "intent_payload_digest",
            "decision_id",
            "scenario_id",
            "leg_id",
            "client_order_id",
            "edge_digest",
            "feasibility_digest",
            "bracket_version",
            "health_version",
            "policy_version",
            "time_in_force",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware")
        for name in ("quantity", "reference_price", "stop_price", "notional", "risk_cash"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.limit_price is not None and (
            not math.isfinite(self.limit_price) or self.limit_price <= 0
        ):
            raise ValueError("limit_price must be finite and positive")
        if self.order_kind is OrderKind.LIMIT and self.limit_price is None:
            raise ValueError("limit order requires a price")
        if self.order_kind is OrderKind.MARKET and self.limit_price is not None:
            raise ValueError("market order cannot carry a limit price")
        if self.post_only and self.order_kind is not OrderKind.LIMIT:
            raise ValueError("post_only requires a limit order")
        if self.action in (OrderAction.ENTRY, OrderAction.ADD) and self.reduce_only:
            raise ValueError("risk-increasing action cannot be reduce_only")
        expected = _digest(
            **_payload_fields(
                approval_id=self.approval_id,
                reservation_id=self.reservation_id,
                reservation_version=self.reservation_version,
                intent_id=self.intent_id,
                intent_payload_digest=self.intent_payload_digest,
                decision_id=self.decision_id,
                scenario_id=self.scenario_id,
                leg_id=self.leg_id,
                client_order_id=self.client_order_id,
                symbol=self.symbol,
                side=self.side,
                action=self.action,
                order_kind=self.order_kind,
                quantity=self.quantity,
                reference_price=self.reference_price,
                limit_price=self.limit_price,
                stop_price=self.stop_price,
                notional=self.notional,
                risk_cash=self.risk_cash,
                leverage=self.leverage,
                reduce_only=self.reduce_only,
                post_only=self.post_only,
                time_in_force=self.time_in_force,
                edge_digest=self.edge_digest,
                feasibility_digest=self.feasibility_digest,
                portfolio_version=self.portfolio_version,
                bracket_version=self.bracket_version,
                health_version=self.health_version,
                kill_epoch=self.kill_epoch,
                policy_version=self.policy_version,
                expires_at=self.expires_at,
            )
        )
        if self.payload_digest != expected:
            raise ValueError("payload digest mismatch")


def build_approved_order(
    *,
    intent: EntryIntent,
    approval: RiskApproval,
    action: OrderAction,
    order_kind: OrderKind,
    client_order_id: str,
    quantity: float,
    limit_price: Optional[float] = None,
    post_only: bool = False,
) -> ApprovedOrder:
    if action in (OrderAction.REDUCE, OrderAction.PROTECT):
        raise ValueError("position-bound management approval is required")
    if (
        approval.intent_id != intent.intent_id
        or approval.intent_payload_digest != intent.payload_digest
        or approval.symbol != intent.symbol
        or approval.side is not intent.side
        or approval.leg_id != intent.leg_id
    ):
        raise ValueError("approval and intent identity mismatch")
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("quantity must be finite and positive")
    if quantity > approval.quantity + 1e-12:
        raise ValueError("quantity exceeds approval")
    reference_price = approval.approved_entry_price
    notional = quantity * reference_price
    risk_cash = quantity * abs(reference_price - approval.stop_price)
    if notional > approval.notional + 1e-9 or risk_cash > approval.risk_cash + 1e-9:
        raise ValueError("rounded order exceeds approved exposure")
    tif = "GTX" if post_only else ("GTC" if order_kind is OrderKind.LIMIT else "IOC")
    core = _payload_fields(
        approval_id=approval.approval_id,
        reservation_id=approval.reservation_id,
        reservation_version=approval.reservation_version,
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        leg_id=intent.leg_id,
        client_order_id=_text(client_order_id, "client_order_id"),
        symbol=intent.symbol,
        side=intent.side,
        action=action,
        order_kind=order_kind,
        quantity=quantity,
        reference_price=reference_price,
        limit_price=limit_price,
        stop_price=approval.stop_price,
        notional=notional,
        risk_cash=risk_cash,
        leverage=approval.leverage,
        reduce_only=False,
        post_only=post_only,
        time_in_force=tif,
        edge_digest=approval.edge_digest,
        feasibility_digest=approval.feasibility_digest,
        portfolio_version=approval.portfolio_version,
        bracket_version=approval.bracket_version,
        health_version=approval.health_version,
        kill_epoch=approval.kill_epoch,
        policy_version=approval.policy_version,
        expires_at=approval.expires_at,
    )
    return ApprovedOrder(
        approval_id=approval.approval_id,
        reservation_id=approval.reservation_id,
        reservation_version=approval.reservation_version,
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        leg_id=intent.leg_id,
        client_order_id=core["client_order_id"],
        symbol=intent.symbol,
        side=intent.side,
        action=action,
        order_kind=order_kind,
        quantity=quantity,
        reference_price=reference_price,
        limit_price=limit_price,
        stop_price=approval.stop_price,
        notional=notional,
        risk_cash=risk_cash,
        leverage=approval.leverage,
        reduce_only=False,
        post_only=post_only,
        time_in_force=tif,
        payload_digest=_digest(**core),
        edge_digest=approval.edge_digest,
        feasibility_digest=approval.feasibility_digest,
        portfolio_version=approval.portfolio_version,
        bracket_version=approval.bracket_version,
        health_version=approval.health_version,
        kill_epoch=approval.kill_epoch,
        policy_version=approval.policy_version,
        expires_at=approval.expires_at,
    )


__all__ = ["ApprovedOrder", "OrderAction", "OrderKind", "build_approved_order"]
