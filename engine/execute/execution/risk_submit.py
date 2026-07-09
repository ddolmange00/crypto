"""Risk-checked order submission helpers.

Automatic execution paths outside ``Executor`` use this module so every broker
order is evaluated by ``RiskEngine`` before it can reach ``submit_order``.
"""

from __future__ import annotations

from uuid import uuid4

from engine.execute.execution.base import Broker, OrderRequest, OrderResult, OrderStatus, PositionSide
from engine.risk.risk.risk_engine import RiskContext, RiskEngine


def build_risk_context(
    broker: Broker,
    risk_engine: RiskEngine,
    symbol: str,
    market_price: float,
) -> RiskContext:
    """Build the live risk context for an execution-side order.

    생산자 계약 봉합(IMP-364, 2026-07-08): portfolio_heat 루프는 *모든* 오픈 포지션의 mark 를
    요구하는데(없으면 fail-closed → leg2/add-on 등 execution-side 주문이 다른 심볼 mark 불명으로
    부당 reject), 기존엔 주문 심볼 mark 하나만 공급했다. 이제 broker 의 전 오픈 포지션 best-known
    mark 를 side-aware 로 공급한다: 자기 심볼=실제 현재가, 그 외=관측 최근가(long=recent_high /
    short=recent_low), 미관측이면 entry_price. heat 루프 자체(IMP-364 fail-closed·entry 자동제외)는
    불변 — 생산자가 관측가를 채울 뿐이다.

    ⚠️ 잔여(safety REFUTE, defer): (S2) entry_price fallback 은 fresh fill(entry≈mark, 정확)엔
    안전하나 **binance_virtual reconcile 재구성 포지션**(recent_high 미설정 + 재시작 전 상승)에선
    entry≠현재가 → 그 sibling heat 과소 가능(IMP-364 F4). 첫 manage cycle 이 recent_high 를 채워
    self-correct(one-cycle transient). 현재 paper 모드=무발동. 근본해결=reconcile Position() 에
    recent_high=mark seed(binance_virtual.py) — 그 venue 사용 시점 defer. (S3) 키를 .upper() 로
    저장하는데 heat 루프는 원본 키 조회 → **대문자 심볼 규약 가정**(현 무해, 소문자 venue 확장 시 정합).
    """
    ctx_update = risk_engine.get_risk_context_update()
    mark_prices = {str(symbol).upper(): float(market_price)}
    try:
        for _sym, _pos in (broker.positions or {}).items():
            _k = str(_sym).upper()
            if _k in mark_prices:
                continue
            _side = getattr(_pos, "side", None)
            if _side == PositionSide.LONG:
                _m = getattr(_pos, "recent_high", None)
            elif _side == PositionSide.SHORT:
                _m = getattr(_pos, "recent_low", None)
            else:
                _m = None
            if _m is None or _m <= 0:
                _e = getattr(_pos, "entry_price", None)
                _m = _e if (_e and _e > 0) else None
            if _m is not None and _m > 0:
                mark_prices[_k] = float(_m)
    except (AttributeError, TypeError):
        pass  # broker.positions 형태 이상 → 자기 심볼만(기존 동작, fail-safe)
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
