"""Risk-checked order submission helpers.

Automatic execution paths outside ``Executor`` use this module so every broker
order is evaluated by ``RiskEngine`` before it can reach ``submit_order``.
"""

from __future__ import annotations

from uuid import uuid4

from engine.execute.execution.base import Broker, OrderRequest, OrderResult, OrderStatus
from engine.risk.risk.risk_engine import RiskContext, RiskEngine


def build_risk_context(
    broker: Broker,
    risk_engine: RiskEngine,
    symbol: str,
    market_price: float,
) -> RiskContext:
    """Build the minimal live risk context for an execution-side order."""
    ctx_update = risk_engine.get_risk_context_update()
    mark_prices = {str(symbol).upper(): float(market_price)}
    return RiskContext(
        equity=float(broker.cash_balance),
        open_positions=broker.positions,
        mark_prices=mark_prices,
        daily_pnl=ctx_update.get("daily_pnl", 0.0),
        consecutive_losses=ctx_update.get("consecutive_losses", 0),
    )


def rejected_order_result(request: OrderRequest, reason: str) -> OrderResult:
    """Return a broker-shaped rejection without touching the broker."""
    order_id = request.client_order_id or f"risk-rej-{uuid4().hex[:12]}"
    return OrderResult(
        order_id=order_id,
        status=OrderStatus.REJECTED,
        request=request,
        reason=reason,
    )


def submit_order_with_risk_gate(
    broker: Broker,
    risk_engine: RiskEngine | None,
    request: OrderRequest,
    market_price: float,
) -> OrderResult:
    """Evaluate ``request`` through ``RiskEngine`` before broker submission."""
    if risk_engine is None:
        return rejected_order_result(request, "risk_engine_missing")

    context = build_risk_context(
        broker,
        risk_engine,
        request.symbol,
        market_price,
    )
    decision = risk_engine.evaluate_order(request, context)
    if not decision.allowed:
        return rejected_order_result(
            request,
            "risk_gate: " + "; ".join(decision.reasons),
        )

    return broker.submit_order(request, market_price)
