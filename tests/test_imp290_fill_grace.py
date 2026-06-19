"""IMP-290 (2026-06-01): Fill grace period — 체결 후 TIME_STOP 유예.

주인님 우려("조기 진입=바닥 가정 압박") 반영: fill 후 grace 분 미만 동안 TIME_STOP
평가만 유예. SL/TP 는 정상 작동. default OFF(격리), .env 로 활성.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from engine.execute.execution import triple_barrier as tb
from engine.execute.execution.base import (
    OrderRequest, OrderSide, Position, PositionSide, TradeStyle,
)
from engine.execute.execution.paper_broker import PaperBroker
from engine.execute.execution.position_monitor import PositionMonitor
from engine.risk.risk.risk_engine import RiskEngine


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_TB_PER_ENGINE_ENABLED", "CRYPTO_TB_FILL_GRACE_ENABLED",
        "CRYPTO_TB_FILL_GRACE_MIN", "CRYPTO_MAX_HOLD_SWING_MIN",
        "CRYPTO_MAX_HOLD_SCALP_MIN", "CRYPTO_TB_EXTEND_ON_PROOF",
    ):
        monkeypatch.delenv(key, raising=False)


def _pos(engine="Scalp1m", style=TradeStyle.SCALP, entry=100_000.0):
    return Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=entry, leverage=3,
        side=PositionSide.LONG, stop_loss=99_000.0,
        take_profit_1=101_000.0, take_profit_2=102_000.0,
        trade_style=style, signal_engine=engine,
        opened_at=datetime.now(timezone.utc),
    )


# ── evaluate_triple_barrier 레벨 (TIME_STOP gating) ─────────────────────────

def test_time_stop_suppressed_within_grace(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")  # Scalp1m max_hold=2
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")  # grace=3
    # hold=2 ≥ max_hold(2) 이지만 grace(3) 미만 → TIME_STOP 미발화
    d = tb.evaluate_triple_barrier(_pos(), 100_000.0, holding_minutes=2)
    assert d is None


def test_time_stop_fires_after_grace(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    d = tb.evaluate_triple_barrier(_pos(), 100_000.0, holding_minutes=3)
    assert d is not None and d.reason == "time_stop"


def test_tp1_not_suppressed_during_grace(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    # grace 중이라도 TP1 도달이면 tp1 청산 (grace 는 TIME_STOP 만 유예)
    d = tb.evaluate_triple_barrier(_pos(), 101_000.0, holding_minutes=2)
    assert d is not None and d.reason == "tp1"


def test_grace_off_parity_time_stop_fires(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "0")
    # explicit grace OFF → hold=2 ≥ max_hold(2) → 기존대로 TIME_STOP
    d = tb.evaluate_triple_barrier(_pos(), 100_000.0, holding_minutes=2)
    assert d is not None and d.reason == "time_stop"


def test_grace_applies_to_swing_style(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SWING_MIN", "2")  # per-engine OFF → style swing=2
    p = _pos(engine="", style=TradeStyle.SWING)
    assert tb.evaluate_triple_barrier(p, 100_000.0, holding_minutes=2) is None  # grace
    d = tb.evaluate_triple_barrier(p, 100_000.0, holding_minutes=3)
    assert d is not None and d.reason == "time_stop"


def test_grace_applies_to_scalp_style(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "2")  # per-engine OFF → style scalp=2
    p = _pos(engine="", style=TradeStyle.SCALP)
    assert tb.evaluate_triple_barrier(p, 100_000.0, holding_minutes=2) is None
    d = tb.evaluate_triple_barrier(p, 100_000.0, holding_minutes=3)
    assert d is not None and d.reason == "time_stop"


def test_fill_grace_minutes_clamped(monkeypatch):
    """S3 가드: 과도한 grace 값은 60분 상한으로 clamp (오설정 방지)."""
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_MIN", "9999")
    assert tb.fill_grace_minutes() == 60
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_MIN", "5")
    assert tb.fill_grace_minutes() == 5
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_MIN", "-1")  # 음수 → default 3
    assert tb.fill_grace_minutes() == 3


def test_within_fill_grace_helper(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    assert tb.within_fill_grace(2) is True
    assert tb.within_fill_grace(3) is False
    assert tb.within_fill_grace(None) is False
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "0")
    assert tb.within_fill_grace(1) is False  # OFF → 유예 없음


# ── PositionMonitor 통합 (TIME_STOP vs SL 분리) ─────────────────────────────

def _make_paper(tmp_path: Path):
    settings = Settings(paper_order_log=tmp_path / "orders.jsonl").validate()
    return PaperBroker(settings), settings


def test_monitor_time_stop_suppressed_within_grace(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "0")
    broker, settings = _make_paper(tmp_path)
    broker.submit_order(OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        stop_loss=99_000.0, take_profit=101_000.0, take_profit_2=102_000.0,
        signal_engine="Scalp1m",
    ), market_price=100_000.0)
    # opened_at 을 2분 전으로 — hold=2 ≥ max_hold(2) 이지만 grace(3) 미만
    broker._positions["BTCUSDT"].opened_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    actions = monitor.check_and_act({"BTCUSDT": 100_000.0})
    assert not any("TIME_STOP" in a for a in actions)
    assert "BTCUSDT" in broker.positions  # 미청산


def test_monitor_sl_fires_during_grace(monkeypatch, tmp_path):
    """grace 중에도 SL hit 는 정상 청산 (grace 는 TIME_STOP 만 유예)."""
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TB_FILL_GRACE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "0")
    broker, settings = _make_paper(tmp_path)
    broker.submit_order(OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        stop_loss=99_000.0, take_profit=101_000.0, take_profit_2=102_000.0,
        signal_engine="Scalp1m",
    ), market_price=100_000.0)
    broker._positions["BTCUSDT"].opened_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    monitor = PositionMonitor(broker, settings, RiskEngine(settings))
    # mark = SL 이하 → SL 발화 (grace 무관)
    actions = monitor.check_and_act({"BTCUSDT": 98_900.0})
    assert any("SL" in a for a in actions)
    assert "BTCUSDT" not in broker.positions  # 청산됨
