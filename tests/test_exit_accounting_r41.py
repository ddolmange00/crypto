"""tests/test_exit_accounting_r41.py — R4-1 학습원장 봉합 (2026-06-13).

검증: ① log_position_exit close 원장 기록 + 가드 ② broker_mode 추출 ③ **핵심**: opener + helper
close → build_learning_positions 가 CLOSED 로 재구성(=그동안 누락되던 청산이 net-R cohort 에 잡힘).
"""
import json

import pytest

from engine.execute.execution.exit_accounting import log_position_exit, broker_mode


class _FakeLogger:
    def __init__(self):
        self.calls = []

    def log_trade(self, **kw):
        self.calls.append(kw)
        return "fakeid"


class _FakeSettings:
    mode = "binance_virtual"


class _FakeBroker:
    def __init__(self, settings=None):
        self._settings = settings


# ── log_position_exit 기본 + 가드 ───────────────────────────────────────────
def test_log_exit_long_to_sell():
    lg = _FakeLogger()
    ok = log_position_exit(lg, symbol="BTCUSDT", direction="LONG", qty=1.0, price=110.0,
                           mode="paper", signal="E", exit_reason="AI_NATIVE_FULL_EXIT")
    assert ok is True
    c = lg.calls[0]
    assert c["side"] == "SELL" and c["direction"] == "LONG"
    assert c["note"] == "full_close"
    assert c["exit_reason"] == "AI_NATIVE_FULL_EXIT"
    assert c["mode"] == "paper"


def test_log_exit_short_to_buy_partial():
    lg = _FakeLogger()
    log_position_exit(lg, symbol="ETHUSDT", direction="SHORT", qty=0.5, price=90.0, partial=True)
    c = lg.calls[0]
    assert c["side"] == "BUY"
    assert c["note"] == "partial_close"
    assert c["exit_reason"] == "PARTIAL_CLOSE"   # 기본 reason


def test_log_exit_guards():
    lg = _FakeLogger()
    assert log_position_exit(None, symbol="X", direction="LONG", qty=1, price=1) is False
    assert log_position_exit(lg, symbol="X", direction="sideways", qty=1, price=1) is False
    assert log_position_exit(lg, symbol="X", direction="LONG", qty=0, price=1) is False
    assert log_position_exit(lg, symbol="X", direction="LONG", qty=1, price=0) is False
    assert log_position_exit(lg, symbol="X", direction="LONG", qty="bad", price=1) is False
    assert lg.calls == []   # 가드된 호출은 log_trade 미접촉


def test_log_exit_failsoft_on_logger_exception():
    class _Boom:
        def log_trade(self, **kw):
            raise RuntimeError("disk full")
    assert log_position_exit(_Boom(), symbol="X", direction="LONG", qty=1, price=1) is False


# ── broker_mode ─────────────────────────────────────────────────────────────
def test_broker_mode_extract():
    assert broker_mode(_FakeBroker(_FakeSettings())) == "binance_virtual"


def test_broker_mode_default():
    assert broker_mode(_FakeBroker(None)) == "paper"
    assert broker_mode(object()) == "paper"
    assert broker_mode(_FakeBroker(_FakeSettings()), default="x") == "binance_virtual"


# ── ⭐ 핵심: leak 봉합 데이터 증명 (opener + helper close → CLOSED 재구성) ─────
def test_r41_helper_close_reconstructs_as_closed(tmp_path):
    from engine.learn.review.trade_logger import TradeLogger
    from engine.learn.review.position_reconstructor import build_learning_positions

    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    # opener (LONG 진입) — mode 일치 필수(pair_id 매칭)
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=1.0, price=100.0,
                 stop_loss=95.0, tp1=110.0, signal="TestEngine", mode="paper",
                 note="open", decision_id="d-r41")
    # R4-1 봉합 경로: helper 가 close 원장 기록(예: LLM FULL_EXIT 가 호출하던 누락 지점)
    ok = log_position_exit(tl, symbol="BTCUSDT", direction="LONG", qty=1.0, price=110.0,
                           mode="paper", signal="TestEngine", exit_reason="AI_NATIVE_FULL_EXIT")
    assert ok is True

    trades = json.loads((tmp_path / "trade_log.json").read_text())
    if isinstance(trades, dict):
        trades = trades.get("trades", [])
    # opener 가 pair_id 로 close 와 매칭됐나
    opener = next(t for t in trades if t["side"] == "BUY")
    closer = next(t for t in trades if t["side"] == "SELL")
    assert opener["pair_id"] == closer["id"]   # full_close 가 opener 매칭

    # build_learning_positions 가 이 청산을 CLOSED 포지션으로 재구성(그동안 누락되던 것)
    positions = build_learning_positions(trades, venue="paper", apply_fill_guard=True)
    assert len(positions) >= 1
    pos = next(p for p in positions if getattr(p, "opener_id", None) == opener["id"])
    assert getattr(pos, "r_multiple_net", None) is not None   # net-R cohort 에 잡힘


# ── action_executor 배선 (LLM 청산 → close 원장) ────────────────────────────
from dataclasses import dataclass as _dc
from datetime import datetime as _dt, timezone as _tz

from engine.execute.execution.base import (
    OrderFill, OrderRequest, OrderResult, OrderStatus, PositionSide,
)
from engine.risk.risk.risk_engine import RiskDecision


@_dc
class _Pos:
    symbol: str
    side: PositionSide
    quantity: float
    entry_price: float
    stop_loss: float
    take_profit_1: float = 0.0
    take_profit_2: float = 0.0
    mark_price: float = 0.0
    trade_style: str = "scalp"
    signal_engine: str = "TestEngine"
    leverage: int = 1


class _FillBroker:
    """reduce_only 청산을 전량 체결하는 최소 broker. _settings 없음 → mode=paper."""
    def __init__(self):
        self.positions = {}
        self.cash_balance = 10_000.0

    def submit_order(self, req, market_price):
        fill = OrderFill(symbol=req.symbol, side=req.side, quantity=req.quantity,
                         price=market_price, fee=0.1, slippage_bps=1.0,
                         timestamp=_dt.now(_tz.utc), realized_pnl=50.0)
        return OrderResult(order_id="x", status=OrderStatus.FILLED, request=req, fill=fill, reason=None)


class _RiskOK:
    def get_risk_context_update(self):
        return {"daily_pnl": 0.0, "consecutive_losses": 0}

    def evaluate_order(self, req, ctx):
        return RiskDecision(True, ())


def _ae(tmp_path, monkeypatch, tl):
    from engine.learn.ai_native.action_executor import ActionExecutor
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    return ActionExecutor(_FillBroker(), kill_switch_check=lambda a: False,
                          risk_engine=_RiskOK(), trade_logger=tl)


def _resp(action, params=None):
    from engine.learn.ai_native.schemas import LLMReviewResponse
    return LLMReviewResponse(
        action=action, confidence=0.8, reasoning="t", params=params or {},
        next_review_in_min=10, risk_flags=[], llm_model="m", llm_latency_ms=1.0, fallback=False,
    )


def _open_and_positions(tmp_path, tl):
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.05, price=67500.0,
                 stop_loss=66800.0, tp1=68500.0, signal="TestEngine", mode="paper", note="open")
    return _Pos("BTCUSDT", PositionSide.LONG, 0.05, 67500.0, 66800.0, mark_price=68500.0)


def _trades(tmp_path):
    return json.loads((tmp_path / "trade_log.json").read_text())


def test_ae_full_exit_logs_close(tmp_path, monkeypatch):
    from engine.learn.review.trade_logger import TradeLogger
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    pos = _open_and_positions(tmp_path, tl)
    ex = _ae(tmp_path, monkeypatch, tl)
    ex.execute(_resp("FULL_EXIT"), pos, current_price=68500.0)
    trades = _trades(tmp_path)
    closer = next((t for t in trades if t["side"] == "SELL"), None)
    opener = next(t for t in trades if t["side"] == "BUY")
    assert closer is not None and closer["note"] == "full_close"
    assert opener["pair_id"] == closer["id"]   # opener 매칭 = cohort 에 잡힘


def test_ae_partial_exit_full_ratio_is_full_close(tmp_path, monkeypatch):
    """Codex S1: exit_ratio=1.0 PARTIAL_EXIT → full_close 로 기록(opener 매칭)."""
    from engine.learn.review.trade_logger import TradeLogger
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    pos = _open_and_positions(tmp_path, tl)
    ex = _ae(tmp_path, monkeypatch, tl)
    ex.execute(_resp("PARTIAL_EXIT", {"exit_ratio": 1.0}), pos, current_price=68500.0)
    trades = _trades(tmp_path)
    closer = next(t for t in trades if t["side"] == "SELL")
    opener = next(t for t in trades if t["side"] == "BUY")
    assert closer["note"] == "full_close"      # ratio=1.0 → full
    assert opener["pair_id"] == closer["id"]    # opener 닫힘(누락 방지)


class _PartialFillBroker:
    """ratio=1.0 요청을 절반만 체결(remaining>0) — 비-paper partial fill 모사."""
    def __init__(self):
        self.positions = {}
        self.cash_balance = 10_000.0

    def submit_order(self, req, market_price):
        fill = OrderFill(symbol=req.symbol, side=req.side, quantity=req.quantity / 2,
                         price=market_price, fee=0.1, slippage_bps=1.0,
                         timestamp=_dt.now(_tz.utc), realized_pnl=25.0)
        return OrderResult(order_id="x", status=OrderStatus.PARTIALLY_FILLED,
                           request=req, fill=fill, reason=None)


def test_ae_full_ratio_but_broker_partial_fill_stays_open(tmp_path, monkeypatch):
    """Codex residual S1: intent_full 이어도 broker 부분체결이면 partial_close → opener 보존."""
    from engine.learn.ai_native.action_executor import ActionExecutor
    from engine.learn.review.trade_logger import TradeLogger
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    pos = _open_and_positions(tmp_path, tl)
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "j.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_DRY_RUN", raising=False)
    ex = ActionExecutor(_PartialFillBroker(), kill_switch_check=lambda a: False,
                        risk_engine=_RiskOK(), trade_logger=tl)
    ex.execute(_resp("PARTIAL_EXIT", {"exit_ratio": 1.0}), pos, current_price=68500.0)
    trades = _trades(tmp_path)
    closer = next(t for t in trades if t["side"] == "SELL")
    opener = next(t for t in trades if t["side"] == "BUY")
    assert closer["note"] == "partial_close"   # 부분체결 → partial 강등
    assert opener["pair_id"] is None            # 잔량 opener 보존(조기 close 방지)


def test_ae_partial_exit_half_ratio_stays_open(tmp_path, monkeypatch):
    from engine.learn.review.trade_logger import TradeLogger
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    pos = _open_and_positions(tmp_path, tl)
    ex = _ae(tmp_path, monkeypatch, tl)
    ex.execute(_resp("PARTIAL_EXIT", {"exit_ratio": 0.5}), pos, current_price=68500.0)
    trades = _trades(tmp_path)
    closer = next(t for t in trades if t["side"] == "SELL")
    opener = next(t for t in trades if t["side"] == "BUY")
    assert closer["note"] == "partial_close"   # ratio<1.0 → partial
    assert opener["pair_id"] is None            # opener 잔량 유지
