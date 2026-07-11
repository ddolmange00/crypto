"""IMP-225 leverage-독립 절대 notional 캡 검증.

근거: 기존 캡 2종(max_order_notional_pct×lev, max_single_symbol_pct margin기준)이
모두 leverage 비례 → 타이트 스탑+고레버리지 시 거대 notional 허용(사이징 역전).
본 캡은 leverage 무관 절대 한도(equity×pct)로 꼬리 차단. default 0 = OFF.
"""
from __future__ import annotations

import pytest

from config.settings import ConfigurationError, Settings
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


@pytest.fixture(autouse=True)
def _isolate_sizing(monkeypatch):
    # abs notional 캡 사이징만 격리 검증 — fee_edge/stop_floor 게이트 OFF 고정.
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")


def _signal(entry=100.0, sl=95.0):
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=entry, stop_loss=sl,
        take_profit_1=entry * 1.05, take_profit_2=entry * 1.10,
        reason="t", analysis_score=85,  # A+ → 10x
    )


def _run(settings):
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    report = ex.execute_signal(_signal(), ctx)
    return broker, report


def test_default_is_active(tmp_path):
    """2026-05-29 주인님 지시 — default 0.50 활성(기존 출혈문제 해결 반영)."""
    settings = Settings(paper_order_log=tmp_path / "o.jsonl").validate()
    assert settings.max_abs_notional_pct == 0.50


def test_disabled_when_zero(tmp_path):
    """명시적 0.0 → 캡 미적용, 기존 risk-binding 사이징(30) 유지."""
    settings = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0,
    ).validate()
    broker, report = _run(settings)
    assert report.status == "filled"
    # risk_budget 150 / risk 5 = 30 (risk-binding)
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(30.0)


def test_caps_position_when_binding(tmp_path):
    """abs cap 0.10 → max notional $1000 → qty 10 (30보다 작게 제한)."""
    settings = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.10,
    ).validate()
    broker, report = _run(settings)
    assert report.status == "filled"
    qty = broker.positions["BTCUSDT"].quantity
    assert qty == pytest.approx(10.0)  # 10000×0.10/100
    # leverage 무관: notional ≤ equity×0.10
    assert qty * 100.0 <= 10000 * 0.10 + 1e-6


def test_never_increases_size(tmp_path):
    """abs cap 은 min() 이므로 사이즈를 키우지 않는다 (큰 pct → 기존값 유지)."""
    settings = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.99,
    ).validate()
    broker, _ = _run(settings)
    # 0.99×10000/100 = 99 > 30 → 기존 risk-binding 30 유지
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(30.0)


def test_caps_tight_stop_oversized_position(tmp_path):
    """타이트 스탑(0.06%)이 notional-binding 으로 250까지 커지던 것을 abs cap 이 차단."""
    settings = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.10,
    ).validate()
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.94,
        take_profit_1=100.6, take_profit_2=101.2, reason="tight", analysis_score=85,
    )
    ex.execute_signal(sig, ctx)
    qty = broker.positions["BTCUSDT"].quantity
    assert qty == pytest.approx(10.0)  # 250 → 10 (abs cap)


def test_validate_rejects_out_of_range():
    with pytest.raises(ConfigurationError):
        Settings(max_abs_notional_pct=1.5).validate()
    with pytest.raises(ConfigurationError):
        Settings(max_abs_notional_pct=-0.1).validate()
