"""IMP-049: EventPositionReducer 단위 + 통합 테스트.

2026-06-05 수정: 기존 테스트는 broker.execute(req) (존재하지 않는 메서드)를 MagicMock
으로 가짜 제공해 통과하던 가짜-인터페이스 테스트였다. 실 broker(PaperBroker /
BinanceFuturesVirtualBroker)는 Broker protocol 의 submit_order(request, market_price)
만 노출한다(engine/execute/execution/base.py). 본 테스트는 그 실제 인터페이스로 교체하고,
실 PaperBroker + 실 RiskEngine 으로 포지션 qty 가 실제 줄어드는지 증명한다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from engine.execute.execution.base import (
    OrderFill,
    OrderResult,
    OrderSide,
    OrderStatus,
    Position,
    PositionSide,
)
from engine.risk.risk.event_position_reducer import EventPositionReducer as _EPR, ReduceResult
from engine.execute.execution.event_reduce_executor import execute_position_reduce


def EventPositionReducer(*args, **kwargs):  # noqa: N802
    """P7: 테스트 전용 shadow — 실행 executor(Execution 층) 자동 주입.
    (프로덕션은 bot_loops 가 reduce_executor=execute_position_reduce 주입.)"""
    kwargs.setdefault("reduce_executor", execute_position_reduce)
    return _EPR(*args, **kwargs)


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_long_position(symbol: str = "BTCUSDT", qty: float = 1.0) -> Position:
    return Position(
        symbol=symbol,
        quantity=qty,
        entry_price=65_000.0,
        leverage=5,
        side=PositionSide.LONG,
        stop_loss=63_000.0,
    )


def _make_short_position(symbol: str = "ETHUSDT", qty: float = 2.0) -> Position:
    return Position(
        symbol=symbol,
        quantity=qty,
        entry_price=3_000.0,
        leverage=5,
        side=PositionSide.SHORT,
        stop_loss=3_200.0,
    )


def _filled_result(req, market_price: float, realized_pnl: float = 0.0) -> OrderResult:
    """실 broker.submit_order 가 반환하는 모양의 FILLED OrderResult (fill 포함).

    order_has_fill() 가 True 가 되려면 status=FILLED + fill 객체가 모두 있어야 한다.
    fill.quantity 는 req.quantity(=reduce_qty)로 설정 — reducer 가 실제 체결 qty 로
    remaining 을 산출하는 경로를 검증.
    """
    return OrderResult(
        order_id="test-reduce",
        status=OrderStatus.FILLED,
        request=req,
        fill=OrderFill(
            symbol=req.symbol,
            side=req.side,
            quantity=req.quantity,
            price=market_price,
            fee=0.0,
            slippage_bps=0.0,
            timestamp=datetime.now(timezone.utc),
            realized_pnl=realized_pnl,
        ),
    )


def _make_broker(positions: dict) -> MagicMock:
    """Broker protocol 의 submit_order(request, market_price) 만 노출하는 mock.

    ⚠️ 의도적으로 execute() 를 제공하지 않는다 — 실 broker 인터페이스와 일치시키기 위함.
    submit_order 는 요청 수량을 그대로 체결한 FILLED 결과를 반환한다.
    """
    broker = MagicMock()
    broker.positions = positions
    broker.submit_order.side_effect = lambda req, market_price: _filled_result(req, market_price)
    # execute 를 호출하면 즉시 실패하도록 — 회귀(다시 execute 로 돌아감) 방지.
    broker.execute.side_effect = AssertionError("event reducer must not call broker.execute")
    return broker


def _make_event_calendar(events: list) -> MagicMock:
    cal = MagicMock()
    cal.get_macro_events.return_value = events
    return cal


def _fomc_event(minutes_to: float = 25.0) -> dict:
    return {
        "name": "FOMC Rate Decision",
        "event_key": "fomc",
        "impact": 5,
        "minutes_to_release": minutes_to,
        "timestamp": "2026-01-15T19:00:00+00:00",
    }


def _cpi_event(minutes_to: float = 20.0) -> dict:
    return {
        "name": "CPI",
        "event_key": "cpi",
        "impact": 4,
        "minutes_to_release": minutes_to,
        "timestamp": "2026-01-15T13:30:00+00:00",
    }


# ── 기본 동작 (mock submit_order) ─────────────────────────────────────────────

class TestEventPositionReducer:

    def test_disabled_returns_empty(self, monkeypatch):
        """CRYPTO_EVENT_REDUCE_ENABLED=0 → 빈 리스트."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "0")
        broker = _make_broker({"BTCUSDT": _make_long_position()})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event()]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert results == []

    def test_no_positions_returns_empty(self, monkeypatch):
        """포지션 없으면 빈 리스트."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        broker = _make_broker({})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event()]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert results == []

    def test_no_events_returns_empty(self, monkeypatch):
        """이벤트 없으면 빈 리스트."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        broker = _make_broker({"BTCUSDT": _make_long_position()})
        reducer = EventPositionReducer(broker, _make_event_calendar([]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert results == []

    def test_fomc_within_window_triggers_reduce(self, monkeypatch):
        """FOMC 25분 전 → 롱 포지션 50% 축소 (submit_order 경유)."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position(qty=2.0)})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})

        assert len(results) == 1
        r = results[0]
        assert r.symbol == "BTCUSDT"
        assert r.success is True
        assert abs(r.reduced_qty - 1.0) < 1e-6  # 50% of 2.0
        assert r.remaining_qty == pytest.approx(1.0)
        broker.submit_order.assert_called_once()
        # submit_order(request, market_price) 형태로 호출됐는지 검증.
        call_args = broker.submit_order.call_args
        assert call_args[0][0].reduce_only is True
        assert call_args[0][0].quantity == pytest.approx(1.0)
        assert call_args[0][1] == pytest.approx(65_000.0)  # market_price 인자 전달

    def test_long_reduce_uses_sell_side(self, monkeypatch):
        """롱 포지션 축소 → OrderSide.SELL 사용."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position(qty=2.0)})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        reducer.check_and_reduce({"BTCUSDT": 65_000.0})

        call_req = broker.submit_order.call_args[0][0]
        assert call_req.side == OrderSide.SELL
        assert call_req.reduce_only is True

    def test_short_position_uses_buy_side(self, monkeypatch):
        """숏 포지션 축소 → OrderSide.BUY 사용."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"ETHUSDT": _make_short_position(qty=4.0)})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        reducer.check_and_reduce({"ETHUSDT": 3_000.0})

        call_req = broker.submit_order.call_args[0][0]
        assert call_req.side == OrderSide.BUY
        assert call_req.reduce_only is True

    def test_low_impact_event_ignored(self, monkeypatch):
        """impact < min_impact → 무시."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        low_impact = {"name": "PMI", "event_key": "pmi", "impact": 2,
                      "minutes_to_release": 20.0, "timestamp": "2026-01-15T15:00:00+00:00"}
        broker = _make_broker({"BTCUSDT": _make_long_position()})
        reducer = EventPositionReducer(broker, _make_event_calendar([low_impact]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert results == []
        broker.submit_order.assert_not_called()

    def test_already_past_event_ignored(self, monkeypatch):
        """minutes_to_release <= 0 (이미 지난 이벤트) → 무시."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        past_event = _fomc_event(minutes_to=-10.0)  # 10분 전에 이미 발표됨
        broker = _make_broker({"BTCUSDT": _make_long_position()})
        reducer = EventPositionReducer(broker, _make_event_calendar([past_event]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert results == []

    def test_event_outside_window_not_triggered(self, monkeypatch):
        """FOMC 35분 전 (window=30분) → 아직 트리거 X."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position()})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(35.0)]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert results == []

    def test_dedup_prevents_double_reduce(self, monkeypatch):
        """같은 이벤트로 두 번 체크해도 한 번만 축소."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position(qty=2.0)})
        cal = _make_event_calendar([_fomc_event(25.0)])
        reducer = EventPositionReducer(broker, cal)

        results1 = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        results2 = reducer.check_and_reduce({"BTCUSDT": 65_000.0})  # 동일 이벤트 재호출

        assert len(results1) == 1
        assert results2 == []  # 두 번째는 dedup으로 스킵
        assert broker.submit_order.call_count == 1

    def test_no_mark_price_returns_failure(self, monkeypatch):
        """mark_price 없으면 success=False, broker 호출 X."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position()})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        results = reducer.check_and_reduce({})  # 가격 없음

        assert len(results) == 1
        assert results[0].success is False
        assert "no mark price" in results[0].reason
        broker.submit_order.assert_not_called()

    def test_broker_rejection_marks_failure(self, monkeypatch):
        """broker 가 REJECTED 반환 시 success=False, remaining=원수량 (order_has_fill 판정)."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position(qty=2.0)})
        # REJECTED 결과(fill 없음) — status 는 있지만 order_has_fill False.
        broker.submit_order.side_effect = lambda req, market_price: OrderResult(
            order_id="rej", status=OrderStatus.REJECTED, request=req,
            reason="risk_gate: blocked",
        )
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})

        assert len(results) == 1
        assert results[0].success is False
        assert results[0].reduced_qty == 0.0
        assert results[0].remaining_qty == pytest.approx(2.0)
        assert "blocked" in results[0].reason

    def test_cpi_event_also_triggers(self, monkeypatch):
        """CPI (impact=4) 이벤트도 트리거."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"SOLUSDT": _make_long_position("SOLUSDT", qty=10.0)})
        reducer = EventPositionReducer(broker, _make_event_calendar([_cpi_event(20.0)]))
        results = reducer.check_and_reduce({"SOLUSDT": 150.0})
        assert len(results) == 1
        assert results[0].success is True

    def test_multiple_positions_all_reduced(self, monkeypatch):
        """다중 포지션 동시 축소."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        positions = {
            "BTCUSDT": _make_long_position("BTCUSDT", qty=1.0),
            "ETHUSDT": _make_short_position("ETHUSDT", qty=2.0),
        }
        mark_prices = {"BTCUSDT": 65_000.0, "ETHUSDT": 3_000.0}
        broker = _make_broker(positions)
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        results = reducer.check_and_reduce(mark_prices)

        assert len(results) == 2
        assert all(r.success for r in results)
        assert broker.submit_order.call_count == 2

    def test_reduce_pct_custom(self, monkeypatch):
        """CRYPTO_EVENT_REDUCE_PCT=0.75 → 75% 축소."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.75")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")

        broker = _make_broker({"BTCUSDT": _make_long_position(qty=4.0)})
        reducer = EventPositionReducer(broker, _make_event_calendar([_fomc_event(25.0)]))
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})

        assert results[0].reduced_qty == pytest.approx(3.0)
        assert results[0].remaining_qty == pytest.approx(1.0)


# ── 통합 테스트 (실 PaperBroker + 실 RiskEngine) — qty 실제 감소 증명 ──────────

class TestEventReducerRealBroker:
    """존재 인터페이스(submit_order)로 실 broker 포지션이 실제로 줄어드는지 증명.

    이것이 기존 가짜-MagicMock 테스트가 가렸던 핵심: submit_order 가 실제로 발주되어
    broker.positions 의 qty 가 축소되는지.
    """

    def _paper_broker(self, tmp_path, monkeypatch):
        from config.settings import Settings
        from engine.execute.execution.paper_broker import PaperBroker
        # 디스크 영속 OFF — 테스트 격리(이전 런의 data/positions_paper.json 미로드).
        monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "0")
        settings = Settings(
            paper_order_log=tmp_path / "orders.jsonl",
            slippage_bps=0.0,
            fee_rate=0.0,
        ).validate()
        return settings, PaperBroker(settings)

    def test_direct_submit_order_reduces_real_position(self, tmp_path, monkeypatch):
        """risk_engine=None 경로 — 실 PaperBroker 포지션 qty 가 절반으로 감소."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")
        from engine.execute.execution.base import OrderRequest

        _settings, broker = self._paper_broker(tmp_path, monkeypatch)
        broker.submit_order(
            OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10),
            market_price=65_000.0,
        )
        assert broker.positions["BTCUSDT"].quantity == pytest.approx(1.0)

        reducer = EventPositionReducer(
            broker, _make_event_calendar([_fomc_event(25.0)]), risk_engine=None,
        )
        results = reducer.check_and_reduce({"BTCUSDT": 65_000.0})

        assert len(results) == 1
        assert results[0].success is True
        # ⭐ 실제 broker 포지션 qty 가 절반으로 줄었는지 증명.
        assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.5)
        assert results[0].remaining_qty == pytest.approx(0.5)
        assert results[0].reduced_qty == pytest.approx(0.5)

    def test_risk_gate_path_reduces_and_records_pnl(self, tmp_path, monkeypatch):
        """risk_engine 주입 경로 — gate 통과 + qty 감소 + 실현손익 risk_engine 반영."""
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")
        from engine.execute.execution.base import OrderRequest
        from engine.risk.risk.risk_engine import RiskEngine
        import engine.risk.risk.risk_engine as re_mod

        # disk 킬스위치 의존성 제거 — 결정적 테스트 (in-memory KillSwitch 는 기본 untripped).
        monkeypatch.setattr(re_mod, "should_block_exit", lambda: False)
        monkeypatch.setattr(re_mod, "should_block_entry", lambda: False)

        _settings, broker = self._paper_broker(tmp_path, monkeypatch)
        broker.submit_order(
            OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10),
            market_price=60_000.0,
        )
        assert broker.positions["BTCUSDT"].quantity == pytest.approx(1.0)

        risk_engine = RiskEngine(_settings)
        reducer = EventPositionReducer(
            broker, _make_event_calendar([_fomc_event(25.0)]), risk_engine=risk_engine,
        )
        # mark 66000 → 0.5 청산 시 realized_pnl = (66000-60000)*0.5 = 3000.
        results = reducer.check_and_reduce({"BTCUSDT": 66_000.0})

        assert len(results) == 1
        assert results[0].success is True
        # ⭐ qty 실제 감소 + risk_engine 일손익에 실현손익 반영.
        assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.5)
        assert risk_engine.get_risk_context_update()["daily_pnl"] == pytest.approx(3_000.0)

    def test_reused_reducer_does_not_double_reduce_same_event(self, tmp_path, monkeypatch):
        """codex-safety S2 회귀 — 동일 reducer 인스턴스를 같은 이벤트 윈도우에서 여러 tick
        호출해도 단 1회만 축소(dedup 보존). bot.py 가 loop 1회 생성·재사용하는 계약을 증명한다.

        (만약 bot.py 가 tick 마다 새 reducer 를 만들면 dedup 이 리셋돼 0.5→0.25→… 반복 축소.)
        """
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")
        from engine.execute.execution.base import OrderRequest

        _settings, broker = self._paper_broker(tmp_path, monkeypatch)
        broker.submit_order(
            OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0, leverage=10),
            market_price=65_000.0,
        )
        reducer = EventPositionReducer(
            broker, _make_event_calendar([_fomc_event(25.0)]), risk_engine=None,
        )
        # tick 1 — 50% 축소.
        r1 = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert len(r1) == 1 and r1[0].success is True
        assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.5)
        # tick 2·3 — 같은 이벤트 → dedup 으로 추가 축소 없음(인스턴스 재사용).
        r2 = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        r3 = reducer.check_and_reduce({"BTCUSDT": 65_000.0})
        assert r2 == []
        assert r3 == []
        # ⭐ qty 는 0.5 그대로 — 0.25 로 더 줄지 않음.
        assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.5)

    def test_reducer_never_calls_execute(self, tmp_path, monkeypatch):
        """회귀 가드 — reducer 가 (존재하지 않는) broker.execute 를 절대 호출하지 않음.

        실 PaperBroker 에는 execute 자체가 없으므로, 회귀(execute 로 복귀)하면
        AttributeError → success=False 가 되어 이 테스트가 깨진다.
        """
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", "30")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_PCT", "0.5")
        monkeypatch.setenv("CRYPTO_EVENT_REDUCE_MIN_IMPACT", "4")
        from engine.execute.execution.base import OrderRequest

        _settings, broker = self._paper_broker(tmp_path, monkeypatch)
        assert not hasattr(broker, "execute")  # 실 broker 인터페이스에 execute 없음
        broker.submit_order(
            OrderRequest(symbol="ETHUSDT", side=OrderSide.BUY, quantity=2.0),
            market_price=3_000.0,
        )
        reducer = EventPositionReducer(
            broker, _make_event_calendar([_fomc_event(25.0)]), risk_engine=None,
        )
        results = reducer.check_and_reduce({"ETHUSDT": 3_000.0})
        assert results[0].success is True
        assert broker.positions["ETHUSDT"].quantity == pytest.approx(1.0)
