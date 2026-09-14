from datetime import datetime, timedelta, timezone
from dataclasses import replace

import pytest

import auto_trade.execution.approval as approval_module
from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.execution.approval import (
    ApprovalConflict,
    ApprovalContext,
)
from auto_trade.execution.models import OrderAction, OrderKind, build_approved_order
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits, VenueBracket
from tests.auto_trade.entry.test_models_idempotency import _cell_key, _evidence, _scenario
from tests.auto_trade.risk.test_engine import _edge, _feasibility


NOW = datetime(2026, 7, 16, 12, 3, tzinfo=timezone.utc)


def _decision_and_intent(
    *,
    symbol: str = "BTCUSDT",
    limits: RiskLimits | None = None,
    equity: float = 10_000.0,
    allow_denial: bool = False,
):
    """한 심볼의 실제 06 승인 + 그 intent.

    ``symbol`` 은 S04(다중 심볼·공유 자본)에서 두 번째 심볼의 승인을 **같은 실경로**로 만들기
    위한 좌표다 — 시나리오·bracket·정체 문자열만 그 심볼로 옮기고 판정은 그대로 06 이 한다.
    두 심볼은 이 픽스처가 **하나의 상관 클러스터**(``btc-beta``)에 넣는다: 라이브에서는
    ``bootstrap._correlation_clusters`` 가 전 심볼을 단일 클러스터(``crypto-majors``)에 넣으므로
    형상은 같고 라벨만 픽스처 것이다(값 자체를 라이브 값이라고 읽으면 안 된다).

    ``equity`` = 이 계좌의 평가자산. 포트폴리오/클러스터 예약 상한이 여기서 파생되므로
    (``risk/sizing.py`` ``portfolio_reservation_cap_cash = equity * max_portfolio_heat_fraction
    - position_risk_cash``), 같은 순간의 펀딩 정산이 승인 결과를 바꾸는 반례를 이 인자로 만든다.
    ``allow_denial`` = 거절도 정상 반환(반례 테스트가 거절 쪽을 읽어야 하므로).
    """
    scenario = _scenario()
    if symbol != scenario.symbol:
        scenario = replace(
            scenario, symbol=symbol, scenario_id=f"scenario-{symbol.lower()}"
        )
    intent = build_entry_intent(
        scenario,
        scenario.legs[0],
        _evidence(),
        # 기본 심볼의 정체 문자열은 종전 그대로다(다른 픽스처가 그 값을 인용한다).
        decision_id="decision-1" if symbol == "BTCUSDT" else f"decision-{symbol.lower()}",
        cell_key=_cell_key(),
    )
    portfolio = PortfolioRiskSnapshot(
        version=9,
        as_of=NOW,
        equity=equity,
        available_balance=equity * 0.8,
        daily_pnl=0.0,
        drawdown_fraction=0.0,
        positions=(),
        reservations=(),
        kill_entries=False,
        kill_epoch=5,
        allowed_symbols=frozenset({"BTCUSDT", symbol}),
        bracket_version="brackets-v1",
        health_version="health-v2",
        correlation_clusters={"BTCUSDT": "btc-beta", symbol: "btc-beta"},
    )
    bracket = VenueBracket(
        symbol=symbol,
        version="brackets-v1",
        max_notional=1_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.004,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(hours=1),
        # ADD-1 venue order grid — fine step / permissive minimums (this test builds an order from a
        # real risk approval; the dust filters are exercised in the risk tests).
        step_size=0.001,
        min_quantity=0.001,
        min_notional=5.0,
    )
    decision = evaluate_entry_intent(
        intent,
        _edge(
            scenario_id=intent.scenario_id, expires_at=NOW + timedelta(hours=1)
        ),
        _feasibility(
            scenario_id=intent.scenario_id, expires_at=NOW + timedelta(seconds=30)
        ),
        portfolio,
        bracket,
        limits or RiskLimits(),
        NOW,
    )
    if not allow_denial:
        assert decision.allowed
    return decision, intent


# ── 같은 시각의 정산/진입 순서 민감도 (S04 검수의 계좌 반례) ────────────────────
def test_a_funding_charge_flips_another_symbols_approval_at_the_same_instant() -> None:
    """8h 펀딩 급의 차감 하나가 다른 심볼의 승인 결과를 뒤집는다 — 레인 순서는 관측 가능하다.

    이것은 **06 엔진의 사실**이다: 사이징이 평가자산에서 파생되므로(``risk/sizing`` — 목표
    명목가·리스크 캐시 전부 ``portfolio.equity`` 곱항) 정산 차감이 거래소 최소 수량 아래로
    밀어내는 계좌가 존재한다. 즉 "정산을 언제 반영했나"가 판정에 실제로 실린다.

    그 사실을 **리플레이가 어떻게 다루는지**는 여기가 아니라 리플레이 쪽 계약이다:
    리플레이는 정산 좌표에서도 라이브 워커 순서를 그대로 쓴다(``replay/driver._LIVE_LANE_ORDER``
    — 라이브 5s 루프는 독립 실행이라 ``entry→manage`` 가 가능하고, 리플레이가 라이브보다
    엄격해지면 거울이 아니다). 그 동등성은
    ``tests/auto_trade/research/replay/test_driver.py::test_the_settlement_instant_decision_matches_the_live_lane_order``
    가 이 반례를 그대로 써서 잠근다.

    금액의 정직한 한계: 이 픽스처의 계좌는 작고(임계 33.33 USDT) 차감은 0.01 USDT(≈0.03%)다 —
    라이브 8h 펀딩(≈0.01% 급)과 같은 크기 축이며, 크게 잡아 결과를 만든 것이 아니다. 시험 대상은
    금액이 아니라 **순서 민감도**이고, 임계 근처의 계좌면 임의로 작은 차감도 같은 뒤집기를 만든다.
    """
    settled_out = 0.01  # 이 순간 계좌를 빠져나가는 펀딩

    before, _ = _decision_and_intent(
        symbol="ETHUSDT", equity=33.34, allow_denial=True
    )
    after, _ = _decision_and_intent(
        symbol="ETHUSDT", equity=33.34 - settled_out, allow_denial=True
    )

    assert before.allowed  # 정산 전 자본으로 읽으면 승인된다(= 라이브 가능 순서의 판정)
    assert not after.allowed  # 정산 후 자본이면 같은 인텐트가 거절된다
    assert after.reasons == ("below_venue_minimum",)


def _order(
    *,
    symbol: str = "BTCUSDT",
    limits: RiskLimits | None = None,
    equity: float = 10_000.0,
):
    decision, intent = _decision_and_intent(symbol=symbol, limits=limits, equity=equity)
    order = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id=(
            "v3-approval-1" if symbol == "BTCUSDT" else f"v3-approval-{symbol.lower()}"
        ),
        quantity=decision.approval.quantity,
    )
    return order, decision


def _context(decision, **changes):
    values = dict(
        now=NOW + timedelta(seconds=1),
        portfolio_version=9,
        reservation_version=decision.reservation.version,
        bracket_version="brackets-v1",
        health_version="health-v2",
        kill_epoch=5,
        kill_entries=False,
    )
    values.update(changes)
    return ApprovalContext(**values)


def test_legacy_approval_ledgers_are_not_authority_gates():
    assert not hasattr(approval_module, "InMemoryApprovalLedger")
    assert not hasattr(approval_module, "SqliteApprovalLedger")
    assert "InMemoryApprovalLedger" not in approval_module.__all__
    assert "SqliteApprovalLedger" not in approval_module.__all__


def test_approved_order_binds_all_upstream_proofs_and_never_increases_quantity():
    order, decision = _order()
    _, intent = _decision_and_intent()
    assert order.payload_digest
    assert order.cell_key == intent.cell_key
    assert order.edge_digest == decision.approval.edge_digest
    assert order.feasibility_digest == decision.approval.feasibility_digest
    assert order.quantity <= decision.approval.quantity
    assert order.notional <= decision.approval.notional

    with pytest.raises(ValueError, match="quantity exceeds approval"):
        build_approved_order(
            intent=_decision_and_intent()[1],
            approval=decision.approval,
            action=OrderAction.ENTRY,
            order_kind=OrderKind.MARKET,
            client_order_id="v3-too-large",
            quantity=decision.approval.quantity + 0.0001,
        )


def test_order_payload_digest_binds_the_point_in_time_cell_key():
    order, _ = _order()

    with pytest.raises(ValueError, match="payload digest mismatch"):
        replace(order, cell_key=replace(order.cell_key, regime="range"))


@pytest.mark.parametrize(
    "change",
    (
        {"expires_at": NOW + timedelta(seconds=4)},
        {"kill_epoch": 99},
        {"health_version": "health-forged"},
        {"reservation_version": 99},
        {"edge_digest": "edge-forged"},
    ),
)
def test_order_payload_digest_binds_every_authority_proof(change):
    order, _ = _order()
    with pytest.raises(ValueError, match="payload digest mismatch"):
        replace(order, **change)


@pytest.mark.parametrize("action", (OrderAction.REDUCE, OrderAction.PROTECT))
def test_entry_approval_cannot_be_reused_for_position_management(action):
    decision, intent = _decision_and_intent()
    with pytest.raises(ValueError, match="position-bound management approval"):
        build_approved_order(
            intent=intent,
            approval=decision.approval,
            action=action,
            order_kind=OrderKind.MARKET,
            client_order_id=f"v3-{action.value}",
            quantity=decision.approval.quantity / 2,
        )


# ── maker E: 실행 경로 축의 digest 바인딩 (설계 깨지는 계약 13 봉합 잠금) ─────────────


def test_execution_route_is_digest_material_and_taker_default_is_absent():
    from auto_trade.entry.execution_policy import EntryExecutionRoute
    from auto_trade.execution.models import _payload_fields  # digest 입력 SSOT

    decision, intent = _decision_and_intent()
    passive = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.LIMIT,
        client_order_id="v3-passive-1",
        quantity=decision.approval.quantity,
        limit_price=99.9,
        post_only=True,
        execution_route=EntryExecutionRoute.PASSIVE_THEN_TAKER,
    )
    taker_limit = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.LIMIT,
        client_order_id="v3-passive-1",
        quantity=decision.approval.quantity,
        limit_price=99.9,
        post_only=True,
        execution_route=EntryExecutionRoute.TAKER,
    )
    # 같은 좌표·같은 수량이라도 "만료 시 잔여를 taker 로 채울 권한"은 다른 승인이다.
    assert passive.payload_digest != taker_limit.payload_digest
    assert passive.execution_route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    # 기본(TAKER) 주문의 digest 입력에는 키 자체가 없다 — 기존 저장 digest 전부 불변.
    order, _ = _order()
    fields = _payload_fields(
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
    )
    assert "execution_route" not in fields


def test_passive_route_requires_a_post_only_limit_entry():
    from dataclasses import replace as _replace

    from auto_trade.entry.execution_policy import EntryExecutionRoute

    decision, intent = _decision_and_intent()
    with pytest.raises(ValueError, match="post-only limit"):
        build_approved_order(
            intent=intent,
            approval=decision.approval,
            action=OrderAction.ENTRY,
            order_kind=OrderKind.MARKET,
            client_order_id="v3-passive-2",
            quantity=decision.approval.quantity,
            execution_route=EntryExecutionRoute.PASSIVE_THEN_TAKER,
        )
