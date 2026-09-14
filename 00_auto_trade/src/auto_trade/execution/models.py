"""Immutable order payload accepted by the V3 execution boundary."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

from auto_trade.entry.execution_policy import EntryExecutionRoute
from auto_trade.entry.models import EntryIntent
from auto_trade.execution.lifecycle import ExecutionProjection
from auto_trade.risk.models import RiskApproval
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


class OrderAction(str, Enum):
    ENTRY = "entry"
    ADD = "add"
    REDUCE = "reduce"
    PROTECT = "protect"


class OrderKind(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP_MARKET = "stop_market"
    TAKE_PROFIT_MARKET = "take_profit_market"


class WorkingType(str, Enum):
    CONTRACT_PRICE = "CONTRACT_PRICE"
    MARK_PRICE = "MARK_PRICE"


@dataclass(frozen=True)
class CampaignDispatchRef:
    """Exact journal authority, stored separately from immutable order identity."""

    campaign_id: str
    campaign_revision: int
    decision_id: str
    origin_revision: Optional[int] = None
    origin_decision_id: Optional[str] = None

    def __post_init__(self):
        for name in ("campaign_id", "decision_id", "origin_decision_id"):
            value = getattr(self, name)
            if value is None and name == "origin_decision_id":
                continue
            if type(value) is not str or not value.strip() or value != value.strip():
                raise ValueError(f"{name} must be a nonempty exact identity")
        for name in ("campaign_revision", "origin_revision"):
            value = getattr(self, name)
            if value is None and name == "origin_revision":
                continue
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if (self.origin_revision is None) != (self.origin_decision_id is None):
            raise ValueError("campaign origin revision/decision must be supplied together")
        if self.origin_revision is not None and self.origin_revision > self.campaign_revision:
            raise ValueError("campaign origin cannot follow the current decision")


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
    working_type: WorkingType,
    parent_client_order_id: Optional[str],
    quantity: float,
    reference_price: float,
    limit_price: Optional[float],
    stop_price: Optional[float],
    take_profit_price: Optional[float],
    notional: float,
    risk_cash: float,
    leverage: int,
    reduce_only: bool,
    close_position: bool,
    post_only: bool,
    time_in_force: str,
    edge_digest: str,
    feasibility_digest: str,
    portfolio_version: int,
    bracket_version: str,
    health_version: str,
    kill_epoch: int,
    policy_version: str,
    approved_at: datetime,
    arming_state: str,
    constraint_bindings: tuple[str, ...],
    expires_at: datetime,
    cell_key: Optional[CellKey],
    legacy_compat: bool = False,
    execution_route: EntryExecutionRoute = EntryExecutionRoute.TAKER,
    source_decision_id: Optional[str] = None,
    allocation_version: str = "",
    distribution_digest: str = "",
) -> dict[str, object]:
    fields = {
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
    if action in (OrderAction.REDUCE, OrderAction.PROTECT):
        fields["take_profit_price"] = take_profit_price
        fields["close_position"] = close_position
        if not legacy_compat:
            fields["parent_client_order_id"] = parent_client_order_id
    else:
        if cell_key is None:
            raise ValueError("risk-increasing payload requires a CellKey")
        fields["cell_key"] = {
            "strategy_id": cell_key.strategy_id,
            "regime": cell_key.regime,
            "side": cell_key.side.value,
            "style": cell_key.style,
        }
        fields["approved_at"] = approved_at.isoformat()
        fields["arming_state"] = arming_state
        fields["constraint_bindings"] = constraint_bindings
    if order_kind in (OrderKind.STOP_MARKET, OrderKind.TAKE_PROFIT_MARKET) and not legacy_compat:
        fields["working_type"] = working_type.value
    # 실행 경로 축 (maker E — 설계 계약 13 "fallback route 가 approval payload digest 에 없음"
    # 봉합): PASSIVE_THEN_TAKER 는 "만료 시 잔여를 같은 logical plan 안에서 taker 로 채울
    # 권한"까지 포함한 승인이므로 digest 에 실려야 한다. 기본 TAKER 는 키를 넣지 않는다 —
    # 기존 저장 digest 전부와 byte-identical (ExecutionEvent 의 fee 키 조건부 편입과 동일 수법).
    if execution_route is not EntryExecutionRoute.TAKER:
        fields["execution_route"] = execution_route.value
    if source_decision_id is not None:
        fields["source_decision_id"] = source_decision_id
    # S07 (R4 §2-c): the allocation identity, folded in ONLY when it exists — every order approved
    # outside an allocation context (management / risk-reducing) and every stored pre-S07 digest
    # stays byte-identical, exactly as the ``execution_route`` key does above.
    if allocation_version:
        fields["allocation_version"] = allocation_version
    if distribution_digest:
        fields["distribution_digest"] = distribution_digest
    return fields


def _digest(**fields: object) -> str:
    encoded = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class PositionRef:
    scenario_id: str
    leg_id: str
    symbol: str
    side: Side

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenario_id", _text(self.scenario_id, "scenario_id"))
        object.__setattr__(self, "leg_id", _text(self.leg_id, "leg_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if not isinstance(self.side, Side):
            raise ValueError("position side must be LONG or SHORT")


@dataclass(frozen=True)
class ManagementApproval:
    management_approval_id: str
    position_ref: PositionRef
    action: OrderAction
    quantity: Optional[float]
    close_position: bool
    stop_price: Optional[float]
    take_profit_price: Optional[float]
    issued_at: datetime
    expires_at: datetime
    source_decision_id: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "management_approval_id",
            _text(self.management_approval_id, "management_approval_id"),
        )
        if not isinstance(self.position_ref, PositionRef):
            raise ValueError("position_ref must be a PositionRef")
        if not isinstance(self.action, OrderAction):
            raise ValueError("action must be an OrderAction")
        if self.action not in (OrderAction.REDUCE, OrderAction.PROTECT):
            raise ValueError("risk-increasing action is not allowed for management approval")
        if not isinstance(self.close_position, bool):
            raise ValueError("close_position must be boolean")
        for name in ("quantity", "stop_price", "take_profit_price"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if self.action is OrderAction.REDUCE:
            if self.quantity is None:
                raise ValueError("REDUCE approval requires quantity")
            if self.stop_price is not None or self.take_profit_price is not None:
                raise ValueError("REDUCE approval cannot carry protection prices")
            # F2 (42 design pass): REDUCE + close_position=True is an immediate full
            # market flatten (quantity = full open) that supersedes a resting bracket;
            # close_position=False is a partial reduce. Both carry the positive quantity
            # validated above and no protective price — the only difference is scope.
        else:
            if self.quantity is not None:
                raise ValueError("PROTECT approval uses the filled position quantity")
            if not self.close_position:
                raise ValueError("PROTECT approval must close the full position")
            if (self.stop_price is None) == (self.take_profit_price is None):
                raise ValueError(
                    "PROTECT approval requires exactly one stop or take-profit price"
                )
        for value, name in (
            (self.issued_at, "issued_at"),
            (self.expires_at, "expires_at"),
        ):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.expires_at <= self.issued_at:
            raise ValueError("management approval expiry must follow issuance")
        if self.source_decision_id is not None:
            object.__setattr__(
                self,
                "source_decision_id",
                _text(self.source_decision_id, "source_decision_id"),
            )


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
    stop_price: Optional[float]
    take_profit_price: Optional[float]
    notional: float
    risk_cash: float
    leverage: int
    reduce_only: bool
    close_position: bool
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
    approved_at: datetime
    arming_state: str
    constraint_bindings: tuple[str, ...]
    expires_at: datetime
    cell_key: Optional[CellKey] = None
    working_type: WorkingType = WorkingType.CONTRACT_PRICE
    parent_client_order_id: Optional[str] = None
    #: B7+B3-① (2026-07-27): WHY this close-side order exists — the durable lineage that lets the
    #: learning cohort separate SIGNAL exits from SYSTEM events (kill flatten pollutes edge cells)
    #: and lets the scan judge "1차 실패" for the second-entry read. Producers: the protective
    #: builder derives "protective_stop"/"take_profit" from the approval shape; the reduce builder
    #: REQUIRES the caller's reason (manage:{situation} / kill_flatten). ``None`` = an ENTRY-side
    #: order (or a legacy row) — never a close.
    close_reason: Optional[str] = None
    #: 실행 경로(maker E) — 05 resolver 의 resolved plan 이 이 승인에 바인딩한 집행 의미.
    #: 기본 TAKER = 기존 전 주문(관리 주문 포함)과 byte-identical(digest 는 비기본일 때만
    #: 키를 편입). PASSIVE_THEN_TAKER 는 ENTRY + post-only LIMIT 에서만 합법이며 "만료 시
    #: 잔여를 같은 logical plan 안에서 taker 로 채울 권한"을 함께 승인한 것이다(계약 13).
    execution_route: EntryExecutionRoute = EntryExecutionRoute.TAKER
    source_decision_id: Optional[str] = None
    #: S07 (R4 §2-c): the joint allocation this order was approved under. ``""`` = approved outside
    #: an allocation context (management / risk-reducing paths), which the fill-time re-check reads
    #: as "nothing to compare" rather than as "verified".
    allocation_version: str = ""
    distribution_digest: str = ""
    #: S12 관측 전용: 이 주문의 경로를 정한 총비용 비교의 항별 근거(``EntryExecutionCost
    #: Comparison.basis`` 를 이어붙인 문자열). **payload digest 에 들어가지 않는다** — 같은
    #: 승인을 재생해도 그때의 북은 다른 값이라, digest 재료로 쓰면 재현이 불가능해진다.
    #: ``""`` = 비교가 없었던 주문(하드 거절로 끝난 taker · 관리/청산 주문 · 레거시).
    execution_cost_basis: str = ""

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
            "arming_state",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        for value, name in (
            (self.approved_at, "approved_at"),
            (self.expires_at, "expires_at"),
        ):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.expires_at <= self.approved_at:
            raise ValueError("order expiry must follow approval")
        bindings = tuple(
            _text(value, "constraint binding") for value in self.constraint_bindings
        )
        if self.action in (OrderAction.ENTRY, OrderAction.ADD):
            if not isinstance(self.cell_key, CellKey):
                raise ValueError("risk-increasing order requires a CellKey")
            if self.cell_key.side is not self.side:
                raise ValueError("order side and CellKey side mismatch")
            if self.arming_state not in {"bootstrap", "armed_tiered"}:
                raise ValueError("risk-increasing order arming_state is invalid")
            if not bindings:
                raise ValueError("risk-increasing order requires constraint bindings")
        elif self.cell_key is not None:
            raise ValueError("management order inherits CellKey in durable facts")
        object.__setattr__(self, "constraint_bindings", bindings)
        if not isinstance(self.working_type, WorkingType):
            raise ValueError("working_type must be a WorkingType")
        if self.parent_client_order_id is not None:
            object.__setattr__(
                self,
                "parent_client_order_id",
                _text(self.parent_client_order_id, "parent_client_order_id"),
            )
        for name in ("quantity", "reference_price", "notional"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name in ("stop_price", "take_profit_price"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be finite and positive")
        if not math.isfinite(self.risk_cash) or self.risk_cash < 0:
            raise ValueError("risk_cash must be finite and non-negative")
        if self.action in (OrderAction.ENTRY, OrderAction.ADD) and self.risk_cash <= 0:
            raise ValueError("risk-increasing action requires positive risk_cash")
        if self.limit_price is not None and (
            not math.isfinite(self.limit_price) or self.limit_price <= 0
        ):
            raise ValueError("limit_price must be finite and positive")
        if self.order_kind is OrderKind.LIMIT and self.limit_price is None:
            raise ValueError("limit order requires a price")
        if self.order_kind is not OrderKind.LIMIT and self.limit_price is not None:
            raise ValueError("non-limit order cannot carry a limit price")
        if self.order_kind is OrderKind.STOP_MARKET and self.stop_price is None:
            raise ValueError("stop-market order requires a stop price")
        if (
            self.order_kind is OrderKind.TAKE_PROFIT_MARKET
            and self.take_profit_price is None
        ):
            raise ValueError("take-profit-market order requires a take-profit price")
        if self.post_only and self.order_kind is not OrderKind.LIMIT:
            raise ValueError("post_only requires a limit order")
        if self.action in (OrderAction.ENTRY, OrderAction.ADD) and self.reduce_only:
            raise ValueError("risk-increasing action cannot be reduce_only")
        if self.action in (OrderAction.REDUCE, OrderAction.PROTECT) and not self.reduce_only:
            raise ValueError("risk-reducing action must be reduce_only")
        if self.action in (OrderAction.ENTRY, OrderAction.ADD) and self.close_position:
            raise ValueError("risk-increasing action cannot close a position")
        if self.action is OrderAction.PROTECT and not self.close_position:
            raise ValueError("protective action must close the full position")
        if (
            self.action is OrderAction.REDUCE
            and self.close_position
            and self.order_kind is not OrderKind.MARKET
        ):
            # A full-flatten reduce (F2) closes the position immediately, so it must be a
            # market order — a resting LIMIT close_position reduce is not a valid flatten.
            raise ValueError("a full-flatten reduce must be an immediate market order")
        if self.action in (OrderAction.ENTRY, OrderAction.ADD):
            if self.parent_client_order_id is not None:
                raise ValueError("risk-increasing order cannot have a parent order")
        elif self.parent_client_order_id is None:
            raise ValueError("management order requires a parent client order id")
        if self.action in (OrderAction.ENTRY, OrderAction.ADD) and self.order_kind in (
            OrderKind.STOP_MARKET,
            OrderKind.TAKE_PROFIT_MARKET,
        ):
            raise ValueError("risk-increasing action cannot use a protective order kind")
        if self.action is OrderAction.PROTECT and self.order_kind not in (
            OrderKind.STOP_MARKET,
            OrderKind.TAKE_PROFIT_MARKET,
        ):
            raise ValueError("protective action requires a protective order kind")
        if self.action is OrderAction.REDUCE and self.order_kind not in (
            OrderKind.MARKET,
            OrderKind.LIMIT,
        ):
            raise ValueError("reduce action requires a market or limit order kind")
        if (
            self.order_kind not in (OrderKind.STOP_MARKET, OrderKind.TAKE_PROFIT_MARKET)
            and self.working_type is not WorkingType.CONTRACT_PRICE
        ):
            raise ValueError("working_type applies only to conditional protective orders")
        if not isinstance(self.execution_route, EntryExecutionRoute):
            raise ValueError("execution_route must be an EntryExecutionRoute")
        if self.execution_route is not EntryExecutionRoute.TAKER:
            if self.action is not OrderAction.ENTRY:
                raise ValueError("passive execution route is an ENTRY-only contract")
            if self.order_kind is not OrderKind.LIMIT or not self.post_only:
                raise ValueError("passive execution route requires a post-only limit order")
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
                working_type=self.working_type,
                parent_client_order_id=self.parent_client_order_id,
                quantity=self.quantity,
                reference_price=self.reference_price,
                limit_price=self.limit_price,
                stop_price=self.stop_price,
                take_profit_price=self.take_profit_price,
                notional=self.notional,
                risk_cash=self.risk_cash,
                leverage=self.leverage,
                reduce_only=self.reduce_only,
                close_position=self.close_position,
                post_only=self.post_only,
                time_in_force=self.time_in_force,
                edge_digest=self.edge_digest,
                feasibility_digest=self.feasibility_digest,
                portfolio_version=self.portfolio_version,
                bracket_version=self.bracket_version,
                health_version=self.health_version,
                kill_epoch=self.kill_epoch,
                policy_version=self.policy_version,
                approved_at=self.approved_at,
                arming_state=self.arming_state,
                constraint_bindings=self.constraint_bindings,
                expires_at=self.expires_at,
                cell_key=self.cell_key,
                execution_route=self.execution_route,
                source_decision_id=self.source_decision_id,
                allocation_version=self.allocation_version,
                distribution_digest=self.distribution_digest,
            )
        )
        if self.payload_digest != expected:
            raise ValueError("payload digest mismatch")
        if self.close_reason is not None:
            if (
                not isinstance(self.close_reason, str)
                or not self.close_reason
                or self.close_reason != self.close_reason.strip().lower()
            ):
                raise ValueError("close_reason must be a lowercase token or None")
            if not (self.reduce_only or self.close_position or self.order_kind in (
                OrderKind.STOP_MARKET, OrderKind.TAKE_PROFIT_MARKET
            )):
                raise ValueError("close_reason only belongs on a close-side order")
        if self.source_decision_id is not None:
            object.__setattr__(
                self,
                "source_decision_id",
                _text(self.source_decision_id, "source_decision_id"),
            )



def legacy_contract_payload_digest(order: ApprovedOrder) -> str:
    """Return the pre-X4b digest only for explicit CONTRACT management replay."""

    if order.action not in (OrderAction.PROTECT, OrderAction.REDUCE):
        raise ValueError("legacy compatibility applies only to management orders")
    if order.working_type is not WorkingType.CONTRACT_PRICE:
        raise ValueError("legacy compatibility cannot substitute MARK_PRICE")
    return _digest(
        **_payload_fields(
            approval_id=order.approval_id,
            reservation_id=order.reservation_id,
            reservation_version=order.reservation_version,
            intent_id=order.intent_id,
            intent_payload_digest=order.intent_payload_digest,
            decision_id=order.decision_id,
            scenario_id=order.scenario_id,
            leg_id=order.leg_id,
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            action=order.action,
            order_kind=order.order_kind,
            working_type=order.working_type,
            parent_client_order_id=order.parent_client_order_id,
            quantity=order.quantity,
            reference_price=order.reference_price,
            limit_price=order.limit_price,
            stop_price=order.stop_price,
            take_profit_price=order.take_profit_price,
            notional=order.notional,
            risk_cash=order.risk_cash,
            leverage=order.leverage,
            reduce_only=order.reduce_only,
            close_position=order.close_position,
            post_only=order.post_only,
            time_in_force=order.time_in_force,
            edge_digest=order.edge_digest,
            feasibility_digest=order.feasibility_digest,
            portfolio_version=order.portfolio_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            policy_version=order.policy_version,
            approved_at=order.approved_at,
            arming_state=order.arming_state,
            constraint_bindings=order.constraint_bindings,
            expires_at=order.expires_at,
            cell_key=order.cell_key,
            legacy_compat=True,
        )
    )


def _build_risk_increasing_order(
    *,
    intent_id: str,
    intent_payload_digest: str,
    decision_id: str,
    scenario_id: str,
    leg_id: str,
    symbol: str,
    side: Side,
    cell_key: CellKey,
    approval: RiskApproval,
    action: OrderAction,
    order_kind: OrderKind,
    client_order_id: str,
    quantity: float,
    limit_price: Optional[float],
    post_only: bool,
    execution_route: EntryExecutionRoute = EntryExecutionRoute.TAKER,
    execution_cost_basis: str = "",
) -> ApprovedOrder:
    """Shared assembler for a risk-increasing (ENTRY / ADD) order from its RiskApproval.

    The 08 ADD lane (``build_add_approved_order``) and the 05 ENTRY lane
    (``build_approved_order``) route through one body so the payload/digest/exposure contract is
    byte-identical for both (no dualization). Identity is verified against the approval (which the
    risk gate minted from the intent), and the notional/risk_cash are re-derived from the worst-fill
    reference so a rounded order can never exceed approved exposure.
    """
    if action in (OrderAction.REDUCE, OrderAction.PROTECT):
        raise ValueError("position-bound management approval is required")
    if (
        approval.intent_id != intent_id
        or approval.intent_payload_digest != intent_payload_digest
        or approval.symbol != symbol
        or approval.side is not side
        or approval.leg_id != leg_id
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
        intent_id=intent_id,
        intent_payload_digest=intent_payload_digest,
        decision_id=decision_id,
        scenario_id=scenario_id,
        leg_id=leg_id,
        client_order_id=_text(client_order_id, "client_order_id"),
        symbol=symbol,
        side=side,
        action=action,
        order_kind=order_kind,
        working_type=WorkingType.CONTRACT_PRICE,
        parent_client_order_id=None,
        quantity=quantity,
        reference_price=reference_price,
        limit_price=limit_price,
        stop_price=approval.stop_price,
        take_profit_price=None,
        notional=notional,
        risk_cash=risk_cash,
        leverage=approval.leverage,
        reduce_only=False,
        close_position=False,
        post_only=post_only,
        time_in_force=tif,
        edge_digest=approval.edge_digest,
        feasibility_digest=approval.feasibility_digest,
        portfolio_version=approval.portfolio_version,
        bracket_version=approval.bracket_version,
        health_version=approval.health_version,
        kill_epoch=approval.kill_epoch,
        policy_version=approval.policy_version,
        approved_at=approval.issued_at,
        arming_state=approval.arming_state,
        constraint_bindings=approval.constraint_bindings,
        expires_at=approval.expires_at,
        cell_key=cell_key,
        execution_route=execution_route,
        # S07 (R4 §2-c): the allocation identity travels from the approval onto the order and into
        # its payload digest, so an order can never be silently re-attributed to a different solve.
        allocation_version=approval.allocation_version,
        distribution_digest=approval.distribution_digest,
    )
    return ApprovedOrder(
        approval_id=approval.approval_id,
        reservation_id=approval.reservation_id,
        reservation_version=approval.reservation_version,
        intent_id=intent_id,
        intent_payload_digest=intent_payload_digest,
        decision_id=decision_id,
        scenario_id=scenario_id,
        leg_id=leg_id,
        client_order_id=core["client_order_id"],
        symbol=symbol,
        side=side,
        action=action,
        order_kind=order_kind,
        quantity=quantity,
        reference_price=reference_price,
        limit_price=limit_price,
        stop_price=approval.stop_price,
        take_profit_price=None,
        notional=notional,
        risk_cash=risk_cash,
        leverage=approval.leverage,
        reduce_only=False,
        close_position=False,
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
        approved_at=approval.issued_at,
        arming_state=approval.arming_state,
        constraint_bindings=approval.constraint_bindings,
        expires_at=approval.expires_at,
        cell_key=cell_key,
        execution_route=execution_route,
        allocation_version=approval.allocation_version,
        distribution_digest=approval.distribution_digest,
        # S12: 관측 전용이라 위 ``core``(digest 재료)에는 **없다**.
        execution_cost_basis=execution_cost_basis,
    )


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
    execution_route: EntryExecutionRoute = EntryExecutionRoute.TAKER,
    execution_cost_basis: str = "",
) -> ApprovedOrder:
    return _build_risk_increasing_order(
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        decision_id=intent.decision_id,
        scenario_id=intent.scenario_id,
        leg_id=intent.leg_id,
        symbol=intent.symbol,
        side=intent.side,
        cell_key=intent.cell_key,
        approval=approval,
        action=action,
        order_kind=order_kind,
        client_order_id=client_order_id,
        quantity=quantity,
        limit_price=limit_price,
        post_only=post_only,
        execution_route=execution_route,
        execution_cost_basis=execution_cost_basis,
    )


def build_add_approved_order(
    *,
    approval: RiskApproval,
    decision_id: str,
    scenario_id: str,
    cell_key: CellKey,
    client_order_id: str,
    quantity: float,
) -> ApprovedOrder:
    """Assemble the ADD ``ApprovedOrder`` (action=ADD, MARKET) from an 08 management RiskApproval.

    Mirror of the ENTRY builder for the 08 ADD lane (42i-g). Identity is sourced from the approval
    (``evaluate_management_intent`` minted it from the ``ManageIntent``: ``intent_id`` ==
    ``manage_intent_id``, ``leg_id`` == the parent position leg, ``approved_entry_price`` == the
    worst-fill add price), plus the three fields the approval does not carry — ``decision_id`` /
    ``scenario_id`` / ``cell_key`` — which the caller threads from the ManageIntent. Kept in
    ``execute.models`` (not importing ``manage.intent``) so there is no manage->execute cycle; the
    approval is the risk-verified SSOT, so no re-check of the intent object is needed here.
    """
    return _build_risk_increasing_order(
        intent_id=approval.intent_id,
        intent_payload_digest=approval.intent_payload_digest,
        decision_id=decision_id,
        scenario_id=scenario_id,
        leg_id=approval.leg_id,
        symbol=approval.symbol,
        side=approval.side,
        cell_key=cell_key,
        approval=approval,
        action=OrderAction.ADD,
        order_kind=OrderKind.MARKET,
        client_order_id=client_order_id,
        quantity=quantity,
        limit_price=None,
        post_only=False,
    )


def _management_payload_digest(approval: ManagementApproval) -> str:
    fields = dict(
        management_approval_id=approval.management_approval_id,
        scenario_id=approval.position_ref.scenario_id,
        leg_id=approval.position_ref.leg_id,
        symbol=approval.position_ref.symbol,
        position_side=approval.position_ref.side.value,
        action=approval.action.value,
        quantity=approval.quantity,
        close_position=approval.close_position,
        stop_price=approval.stop_price,
        take_profit_price=approval.take_profit_price,
        issued_at=approval.issued_at.isoformat(),
        expires_at=approval.expires_at.isoformat(),
    )
    # Preserve byte identity for legacy/boot protection approvals that have no logical manage
    # decision. Adding a JSON null would invalidate every already-prepared order on restart.
    if approval.source_decision_id is not None:
        fields["source_decision_id"] = approval.source_decision_id
    return _digest(**fields)


def pre_source_management_intent_digest(order: ApprovedOrder) -> str:
    """Reproduce only the management approval digest used before lineage was added."""
    if order.action not in (OrderAction.PROTECT, OrderAction.REDUCE):
        raise ValueError("pre-source compatibility applies only to management orders")
    position_side = Side.SHORT if order.side is Side.LONG else Side.LONG
    return _digest(
        management_approval_id=order.approval_id,
        scenario_id=order.scenario_id,
        leg_id=order.leg_id,
        symbol=order.symbol,
        position_side=position_side.value,
        action=order.action.value,
        quantity=(None if order.close_position else order.quantity),
        close_position=order.close_position,
        stop_price=order.stop_price,
        take_profit_price=order.take_profit_price,
        issued_at=order.approved_at.isoformat(),
        expires_at=order.expires_at.isoformat(),
    )


def pre_source_management_payload_digest(
    order: ApprovedOrder, *, legacy_compat: bool = False
) -> str:
    """Reproduce a pre-``source_decision_id`` management order digest for restart only."""
    old_intent_digest = pre_source_management_intent_digest(order)
    return _digest(
        **_payload_fields(
            approval_id=order.approval_id,
            reservation_id=order.reservation_id,
            reservation_version=order.reservation_version,
            intent_id=order.intent_id,
            intent_payload_digest=old_intent_digest,
            decision_id=order.decision_id,
            scenario_id=order.scenario_id,
            leg_id=order.leg_id,
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            action=order.action,
            order_kind=order.order_kind,
            working_type=order.working_type,
            parent_client_order_id=order.parent_client_order_id,
            quantity=order.quantity,
            reference_price=order.reference_price,
            limit_price=order.limit_price,
            stop_price=order.stop_price,
            take_profit_price=order.take_profit_price,
            notional=order.notional,
            risk_cash=order.risk_cash,
            leverage=order.leverage,
            reduce_only=order.reduce_only,
            close_position=order.close_position,
            post_only=order.post_only,
            time_in_force=order.time_in_force,
            edge_digest=order.edge_digest,
            feasibility_digest=order.feasibility_digest,
            portfolio_version=order.portfolio_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            policy_version=order.policy_version,
            approved_at=order.approved_at,
            arming_state=order.arming_state,
            constraint_bindings=order.constraint_bindings,
            expires_at=order.expires_at,
            cell_key=order.cell_key,
            legacy_compat=legacy_compat,
            source_decision_id=None,
        )
    )
def _build_management_order(
    approval: ManagementApproval,
    projection: ExecutionProjection,
    *,
    client_order_id: str,
    quantity: float,
    order_kind: OrderKind,
    working_type: WorkingType = WorkingType.CONTRACT_PRICE,
    validate_protective_side: bool = True,
    close_reason: Optional[str] = None,
) -> ApprovedOrder:
    if projection.average_fill_price is None:
        raise ValueError("management order requires a filled average price")
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("management quantity must be finite and positive")
    reference_price = projection.average_fill_price
    position = approval.position_ref
    # ``validate_protective_side`` re-checks the stop/TP against THIS projection's fill price. That is
    # the right reference for an ENTRY-armed bracket (the stop opens below the entry fill), but WRONG
    # for a management re-arm or an exit reconstruction: a tighten to a stop ABOVE a leg's own fill
    # (a profit-lock, or an average-down ADD's below-entry dip fill under a blended-breakeven stop)
    # is still a valid protective move — it just references the MARK, not the fill. The manage layer
    # already validates loss-side against the frame mark (``_require_loss_side`` in manage.intent), and
    # the exit reconstruction rebuilds a DURABLE, already-validated stop, so both pass
    # ``validate_protective_side=False`` to skip this stale-reference re-check (S1: 평단↓ ADD tighten).
    if approval.action is OrderAction.PROTECT and validate_protective_side:
        # Protective prices must sit on the correct side of the fill: the stop
        # on the loss side, the take-profit on the gain side — a wrong-side
        # closePosition trigger fires immediately instead of protecting.
        if approval.stop_price is not None:
            loss_side_ok = (
                approval.stop_price < reference_price
                if position.side is Side.LONG
                else approval.stop_price > reference_price
            )
            if not loss_side_ok:
                raise ValueError("protective stop must be on the loss side of the fill")
        if approval.take_profit_price is not None:
            gain_side_ok = (
                approval.take_profit_price > reference_price
                if position.side is Side.LONG
                else approval.take_profit_price < reference_price
            )
            if not gain_side_ok:
                raise ValueError(
                    "protective take-profit must be on the gain side of the fill"
                )
    order_side = Side.SHORT if position.side is Side.LONG else Side.LONG
    position_identity = (
        f"mgmt:{position.scenario_id}:{position.leg_id}:"
        f"{position.symbol}:{position.side.value}"
    )
    approval_digest = _management_payload_digest(approval)
    stop_price = approval.stop_price if approval.action is OrderAction.PROTECT else None
    take_profit_price = (
        approval.take_profit_price if approval.action is OrderAction.PROTECT else None
    )
    risk_cash = (
        quantity * abs(reference_price - stop_price)
        if stop_price is not None
        else 0.0
    )
    notional = quantity * reference_price
    reservation_id = f"{position_identity}:reservation"
    intent_id = f"{position_identity}:{approval.action.value}:{order_kind.value}"
    core = _payload_fields(
        approval_id=approval.management_approval_id,
        reservation_id=reservation_id,
        reservation_version=1,
        intent_id=intent_id,
        intent_payload_digest=approval_digest,
        decision_id=f"mgmt:{approval.management_approval_id}",
        scenario_id=position.scenario_id,
        leg_id=position.leg_id,
        client_order_id=_text(client_order_id, "client_order_id"),
        symbol=position.symbol,
        side=order_side,
        action=approval.action,
        order_kind=order_kind,
        working_type=working_type,
        parent_client_order_id=projection.client_order_id,
        quantity=quantity,
        reference_price=reference_price,
        limit_price=None,
        stop_price=stop_price,
        take_profit_price=take_profit_price,
        notional=notional,
        risk_cash=risk_cash,
        leverage=1,
        reduce_only=True,
        close_position=approval.close_position,
        post_only=False,
        time_in_force="GTC" if order_kind is not OrderKind.MARKET else "IOC",
        edge_digest="mgmt:risk-reducing",
        feasibility_digest="mgmt:risk-reducing",
        portfolio_version=0,
        bracket_version="mgmt:not-applicable",
        health_version="mgmt:not-applicable",
        kill_epoch=0,
        policy_version="mgmt:risk-reducing:v1",
        approved_at=approval.issued_at,
        arming_state="management",
        constraint_bindings=("management:risk-reducing",),
        expires_at=approval.expires_at,
        cell_key=None,
        source_decision_id=approval.source_decision_id,
    )
    return ApprovedOrder(
        approval_id=approval.management_approval_id,
        reservation_id=reservation_id,
        reservation_version=1,
        intent_id=intent_id,
        intent_payload_digest=approval_digest,
        decision_id=f"mgmt:{approval.management_approval_id}",
        scenario_id=position.scenario_id,
        leg_id=position.leg_id,
        client_order_id=core["client_order_id"],
        symbol=position.symbol,
        side=order_side,
        action=approval.action,
        order_kind=order_kind,
        quantity=quantity,
        reference_price=reference_price,
        limit_price=None,
        stop_price=stop_price,
        take_profit_price=take_profit_price,
        notional=notional,
        risk_cash=risk_cash,
        leverage=1,
        reduce_only=True,
        close_position=approval.close_position,
        post_only=False,
        time_in_force=core["time_in_force"],
        payload_digest=_digest(**core),
        edge_digest=core["edge_digest"],
        feasibility_digest=core["feasibility_digest"],
        portfolio_version=0,
        bracket_version=core["bracket_version"],
        health_version=core["health_version"],
        kill_epoch=0,
        policy_version=core["policy_version"],
        approved_at=approval.issued_at,
        arming_state="management",
        constraint_bindings=("management:risk-reducing",),
        expires_at=approval.expires_at,
        cell_key=None,
        close_reason=close_reason,
        working_type=working_type,
        parent_client_order_id=projection.client_order_id,
        source_decision_id=approval.source_decision_id,
    )


def build_protective_order(
    management_approval: ManagementApproval,
    projection: ExecutionProjection,
    *,
    client_order_id: str,
    working_type: WorkingType = WorkingType.CONTRACT_PRICE,
    validate_protective_side: bool = True,
) -> ApprovedOrder:
    if management_approval.action is not OrderAction.PROTECT:
        raise ValueError("protective order requires a PROTECT management approval")
    order_kind = (
        OrderKind.STOP_MARKET
        if management_approval.stop_price is not None
        else OrderKind.TAKE_PROFIT_MARKET
    )
    return _build_management_order(
        management_approval,
        projection,
        client_order_id=client_order_id,
        quantity=projection.cumulative_filled_quantity,
        order_kind=order_kind,
        working_type=working_type,
        validate_protective_side=validate_protective_side,
        # Lineage derives from the approval SHAPE — a stop-side arm is a protective stop, a
        # tp-side arm banks profit. Every protective caller (entry bracket, manage rearm, boot
        # rebuild) means exactly this, so no caller threading is needed here.
        close_reason=(
            "protective_stop"
            if management_approval.stop_price is not None
            else "take_profit"
        ),
    )


def build_reduce_order(
    management_approval: ManagementApproval,
    projection: ExecutionProjection,
    *,
    client_order_id: str,
    close_reason: str,
) -> ApprovedOrder:
    # 안전 F5: a RISK-REDUCING order must never fail on a descriptive field's formatting — the
    # builder NORMALIZES (strict rejection stays in the dataclass validator for direct constructors).
    close_reason = close_reason.strip().lower()
    if management_approval.action is not OrderAction.REDUCE:
        raise ValueError("reduce order requires a REDUCE management approval")
    quantity = management_approval.quantity
    if quantity is None:
        raise ValueError("reduce order requires an approved quantity")
    filled = projection.cumulative_filled_quantity
    if management_approval.close_position:
        # F2 immediate full flatten: quantity is the full open, bounded above only by the
        # filled quantity. A snapshot drift where quantity > filled fails closed here and is
        # retried next tick against a fresher projection (intended self-healing — the effect
        # store's own reduce guard, effect_store.py:2734-2747, also rejects delta > current),
        # never a silently lost flatten.
        if quantity > filled + 1e-12:
            raise ValueError("flatten quantity cannot exceed the filled quantity")
    elif quantity >= filled:
        raise ValueError(
            "reduce quantity must stay below the filled quantity; full close is PROTECT"
        )
    return _build_management_order(
        management_approval,
        projection,
        client_order_id=client_order_id,
        quantity=quantity,
        order_kind=OrderKind.MARKET,
        close_reason=close_reason,
    )


__all__ = [
    "ApprovedOrder",
    "CampaignDispatchRef",
    "ManagementApproval",
    "OrderAction",
    "OrderKind",
    "PositionRef",
    "WorkingType",
    "build_add_approved_order",
    "build_approved_order",
    "build_protective_order",
    "build_reduce_order",
    "legacy_contract_payload_digest",
    "pre_source_management_payload_digest",
    "pre_source_management_intent_digest",
]
