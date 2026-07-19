"""IMP-284 ③-C Slice6 — executor ladder 실발주(leg1 MARKET + leg2 post-only LIMIT) 통합 검증.

핵심 불변식:
- execute ON → leg1 qty=plan.legs[0].qty(축소) + leg2 LIMIT post_only 발주 + registry working.
- execute OFF(default) → 전량 MARKET, leg2 없음(parity).
- leg2 실패해도 leg1 유지(degraded). paper mode → leg2 미발주.
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone

import pytest

from trade.execute.base import (
    OrderFill, OrderRequest, OrderResult, OrderSide, OrderStatus, OrderType,
    Position, PositionSide,
)
from trade.execute.maker_order_registry import (
    STATUS_WORKING, get_maker_working_order_registry,
    reset_maker_working_order_registry_singleton,
)
from trade.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


class _FakeVirtualBroker:
    """binance_virtual 흉내 — leg1 MARKET=FILLED+position, leg2 LIMIT=NEW(resting)."""
    def __init__(self):
        self.cash_balance = 10000.0
        self.positions = {}
        self.submitted = []
        self._client = object()  # binance_virtual 감지용(get_order 는 lifecycle 만 사용)

    def _position_guard(self):
        return contextlib.nullcontext()

    def _get_symbol_filter_values(self, symbol):
        return {"step_size": 0.001, "min_qty": 0.001, "tick_size": 0.1, "min_notional": 5.0}

    def submit_order(self, request: OrderRequest, market_price: float) -> OrderResult:
        self.submitted.append(request)
        if request.order_type == OrderType.LIMIT:
            return OrderResult(order_id="L2", status=OrderStatus.NEW, request=request, fill=None)
        fill = OrderFill(
            symbol=request.symbol, side=request.side, quantity=request.quantity,
            price=market_price, fee=0.0, slippage_bps=0.0,
            timestamp=datetime.now(timezone.utc), realized_pnl=0.0)
        self.positions[request.symbol] = Position(
            symbol=request.symbol, quantity=request.quantity, entry_price=market_price,
            leverage=request.leverage,
            side=PositionSide.LONG if request.side == OrderSide.BUY else PositionSide.SHORT,
            stop_loss=request.stop_loss, take_profit_1=request.take_profit,
            take_profit_2=request.take_profit_2)
        return OrderResult(order_id="L1", status=OrderStatus.FILLED, request=request, fill=fill)


@pytest.fixture
def _ladder_exec_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LADDER_EXECUTE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_ALLOW_FIXED_FALLBACK", "1")
    monkeypatch.delenv("CRYPTO_LADDER_ENTRY_ENGINES", raising=False)
    monkeypatch.setenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "maker_orders.json"))
    reset_maker_working_order_registry_singleton()
    yield
    reset_maker_working_order_registry_singleton()


def _executor(tmp_path, mode):
    from config.settings import Settings
    from trade.entry.executor import Executor
    from trade.learn.trade_logger import TradeLogger
    # ladder 총 notional(leg1+leg2)은 단일진입보다 큼(leg2 가 SL 근접→같은 risk 로 더 많은 qty).
    # success 경로 검증 위해 notional cap 을 충분히 높임(실운영 cap 결합은 codex 검토 사항).
    settings = Settings(
        mode=mode, paper_order_log=tmp_path / "o.jsonl",
        max_abs_notional_pct=1.0, max_order_notional_pct=1.0,
    ).validate()
    broker = _FakeVirtualBroker()
    tl = TradeLogger(log_path=str(tmp_path / "trade_log.json"))
    ex = Executor(settings, broker, RiskEngine(settings), trade_logger=tl)
    return ex, broker


def _sig():
    # 2026-07-07: ladder 자격이 trade_style(day/swing) 기준 → execute 경로 검증 위해 swing 명시.
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=98.0,
        take_profit_1=104.0, take_profit_2=106.0, reason="t",
        engine_name="FibonacciPullback", analysis_score=85, trade_style="swing")


def _ctx(broker):
    return RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                       mark_prices={"BTCUSDT": 100.0})


def test_ladder_execute_splits_leg1_leg2(tmp_path, _ladder_exec_env):
    ex, broker = _executor(tmp_path, "binance_virtual")
    rep = ex.execute_signal(_sig(), _ctx(broker))
    # leg1 MARKET 체결 + leg2 LIMIT post_only 발주 둘 다 제출.
    market_orders = [o for o in broker.submitted if o.order_type == OrderType.MARKET]
    limit_orders = [o for o in broker.submitted if o.order_type == OrderType.LIMIT]
    assert len(market_orders) == 1 and len(limit_orders) == 1
    assert limit_orders[0].post_only is True and limit_orders[0].price < 100.0  # 구조 지지선(아래)
    # registry 에 leg2 working record.
    reg = get_maker_working_order_registry()
    working = reg.working_orders_for("BTCUSDT")
    assert len(working) == 1 and working[0].status == STATUS_WORKING
    assert working[0].intent == "ladder_leg2"
    assert working[0].parent_position_qty_before is not None  # parent snapshot


def test_pending_leg2_blocks_new_entry(tmp_path, _ladder_exec_env):
    # Codex S1-2: pending leg2 working 이 있는데 포지션은 없는 edge(포지션 닫혔으나 leg2 resting)
    # → maker working-order 가드가 신규 진입 차단(duplicate guard 백스톱). ladder ON 에서 가드 발동.
    from decimal import Decimal
    from trade.execute.maker_order_registry import MakerOrderRecord, STATUS_WORKING
    ex, broker = _executor(tmp_path, "binance_virtual")
    reg = get_maker_working_order_registry()
    reg.add(MakerOrderRecord(
        client_order_id="leg2-x", symbol="BTCUSDT", side="BUY", status=STATUS_WORKING,
        price=Decimal("99.3"), orig_qty=Decimal("0.5"), intent="ladder_leg2"))
    # 포지션 없음(broker.positions 비어있음) → duplicate guard 안 걸림 → maker 가드가 차단해야.
    rep = ex.execute_signal(_sig(), _ctx(broker))
    assert rep.status == "blocked" and "maker_working_order" in (rep.reason or "")


def test_leg2_clipped_to_notional_cap_not_rejected(tmp_path, _ladder_exec_env):
    # 품질개선: 기본 notional cap(abs 0.5)에서 leg2 가 reject(degraded) 대신 cap 에 맞게 축소 발주.
    # 2026-07-16: leg1+leg2 **공동** abs 예약 — leg2 가 잔량 고아(수 qty)가 아니라 의미 있는 비중.
    from config.settings import Settings
    from trade.entry.executor import Executor
    from trade.learn.trade_logger import TradeLogger
    settings = Settings(mode="binance_virtual", paper_order_log=tmp_path / "o.jsonl").validate()
    broker = _FakeVirtualBroker()
    tl = TradeLogger(log_path=str(tmp_path / "trade_log.json"))
    ex = Executor(settings, broker, RiskEngine(settings), trade_logger=tl)
    ex.execute_signal(_sig(), _ctx(broker))
    # leg2 LIMIT 발주됨(축소되어 통과). registry working 존재.
    limit_orders = [o for o in broker.submitted if o.order_type == OrderType.LIMIT]
    assert len(limit_orders) == 1
    reg = get_maker_working_order_registry()
    working = reg.working_orders_for("BTCUSDT")
    assert len(working) == 1 and working[0].status == STATUS_WORKING
    # 축소된 leg2 + leg1 총 notional 이 abs cap(equity×0.5) 이내.
    leg1_qty = broker.positions["BTCUSDT"].quantity
    leg2_qty = float(working[0].orig_qty)
    leg2_px = float(working[0].price)
    total_notional = leg1_qty * 100.0 + leg2_qty * leg2_px  # leg1 fill @ market 100
    assert total_notional <= broker.cash_balance * 0.50 + 1.0
    # 2차가 1차의 5% 미만 잔량 고아가 아님 (공동 예약)
    assert leg2_qty >= leg1_qty * 0.15


def test_paper_mode_resting_sim_explicit_off_no_leg2(tmp_path, _ladder_exec_env, monkeypatch):
    # resting-sim 명시 OFF(rollback) 시 paper 는 resting LIMIT 불가 → ladder execute
    # 게이트 OFF(전량 MARKET, leg2 없음). default(ON) paper leg2 는 P3 테스트가 검증.
    monkeypatch.setenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "0")
    ex, broker = _executor(tmp_path, "paper")
    ex.execute_signal(_sig(), _ctx(broker))
    assert all(o.order_type == OrderType.MARKET for o in broker.submitted)
    reg = get_maker_working_order_registry()
    assert reg.working_orders_for("BTCUSDT") == []


def test_execute_off_full_market_no_leg2(tmp_path, monkeypatch):
    # execute flag OFF(default) → 전량 MARKET, leg2 없음(parity).
    monkeypatch.setenv("CRYPTO_LADDER_ENTRY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LADDER_EXECUTE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "m.json"))
    reset_maker_working_order_registry_singleton()
    ex, broker = _executor(tmp_path, "binance_virtual")
    ex.execute_signal(_sig(), _ctx(broker))
    assert all(o.order_type == OrderType.MARKET for o in broker.submitted)
    assert len([o for o in broker.submitted if o.order_type == OrderType.LIMIT]) == 0
    reset_maker_working_order_registry_singleton()


# ── W5 마감 deep-review #9: executor→pending_maker query_fn 배선 e2e ──
# executor 가 broker._client.get_order 로 query_fn 클로저를 조립·전달하는지(leg2 REJECTED
# 반환=lost-response 시 실접수 확인 → orphan 방지) end-to-end pin. 구 테스트는 _client=object()
# (get_order 없음)이라 배선 미검증이었음.

class _LostResponseLimitBroker(_FakeVirtualBroker):
    """leg2 LIMIT 을 REJECTED 반환(binance_virtual lost-response 시뮬) + _client.get_order 는
    실접수(NEW) 확인 — executor 가 query_fn 을 조립·전달했다면 registry WORKING 유지돼야."""

    def __init__(self):
        super().__init__()
        import types as _t
        self._client = _t.SimpleNamespace(
            get_order=lambda symbol, orig_client_order_id=None: _t.SimpleNamespace(
                ok=True, status="NEW", order_id=7777),
        )

    def submit_order(self, request, market_price):
        if request.order_type == OrderType.LIMIT:
            self.submitted.append(request)
            return OrderResult(order_id=None, status=OrderStatus.REJECTED,
                               request=request, reason="lost-response", fill=None)
        return super().submit_order(request, market_price)


def test_leg2_lost_ack_query_fn_wired_keeps_working(tmp_path, _ladder_exec_env):
    from config.settings import Settings
    from trade.entry.executor import Executor
    from trade.learn.trade_logger import TradeLogger
    settings = Settings(
        mode="binance_virtual", paper_order_log=tmp_path / "o.jsonl",
        max_abs_notional_pct=1.0, max_order_notional_pct=1.0,
    ).validate()
    broker = _LostResponseLimitBroker()
    ex = Executor(settings, broker, RiskEngine(settings),
                  trade_logger=TradeLogger(log_path=str(tmp_path / "trade_log.json")))

    ex.execute_signal(_sig(), _ctx(broker))

    # query_fn 배선 성공 → REJECTED 반환에도 get_order 실접수 확인 → registry WORKING(order_id 갱신).
    reg = get_maker_working_order_registry()
    working = reg.working_orders_for("BTCUSDT")
    assert len(working) == 1 and working[0].status == STATUS_WORKING
    assert working[0].order_id == 7777   # get_order 가 준 실접수 id
