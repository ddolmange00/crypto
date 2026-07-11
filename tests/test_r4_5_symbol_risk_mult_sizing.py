"""tests/test_r4_5_symbol_risk_mult_sizing.py — R4-5 비대칭 봉합 (2026-06-13).

symbol_risk_multiplier 가 RiskEngine validation(risk_engine:554/620)에만 곱해지고 _position_size
(executor:1940)는 모르던 비대칭 → multiplier 설정 심볼이 full-risk 사이징돼 validation cap 초과로
거부되던 R4-5. 이제 사이징도 sym_mult 적용(대칭) → 설정 의도대로 *축소 사이징*.

harness = test_cap_binding_pin 동형(fee_edge/stop_floor OFF, abs cap OFF).
"""
from __future__ import annotations

import pytest

from config.settings import Settings
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")


def _run(settings, symbol="ETHUSDT"):
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={symbol: 100.0},
    )
    sig = TradeSignal(
        symbol=symbol, side="long", entry_price=100.0, stop_loss=95.0,
        take_profit_1=105.0, take_profit_2=110.0, reason="t", analysis_score=85,
    )
    return broker, ex.execute_signal(sig, ctx)


def _settings(tmp_path, mult=None):
    return Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0,
        max_order_notional_pct=0.99, max_single_symbol_pct=0.99,
        symbol_risk_multiplier=mult,
    ).validate()


def test_no_multiplier_baseline(tmp_path):
    """multiplier 미설정 → risk-binding 30 (sym_mult=1.0, byte-identical)."""
    broker, report = _run(_settings(tmp_path, mult=None))
    assert report.status == "filled"
    assert broker.positions["ETHUSDT"].quantity == pytest.approx(30.0)


def test_symbol_multiplier_reduces_size_and_fills(tmp_path):
    """R4-5: ETH sym_mult=0.5 → 사이징도 0.5× (qty 15) + validation 통과(거부 아님)."""
    broker, report = _run(_settings(tmp_path, mult={"ETHUSDT": 0.5}))
    assert report.status == "filled"                      # 거부 아님(R4-5 비대칭이면 blocked였음)
    assert broker.positions["ETHUSDT"].quantity == pytest.approx(15.0)   # 30 × 0.5


def test_multiplier_only_affects_listed_symbol(tmp_path):
    """dict 부재 심볼(BTC)은 1.0 = byte-identical(30). 대칭 적용이 다른 심볼 무영향."""
    broker, report = _run(_settings(tmp_path, mult={"ETHUSDT": 0.5}), symbol="BTCUSDT")
    assert report.status == "filled"
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(30.0)
