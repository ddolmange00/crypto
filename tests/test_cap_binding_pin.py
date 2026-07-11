"""tests/test_cap_binding_pin.py — sizing cap 동작 pin (R0 안전망, 2026-06-13).

PIPELINE_RESTRUCTURE R0-2: per-order / single-symbol notional cap 의 *현재 동작*을 고정한다.
U2-B/R3(sizing 통합·EntryGeometryMetrics) 리팩터가 cap 을 byte-identical 보존하는지 회귀로 증명하는
ground-truth. abs notional cap 은 test_abs_notional_cap.py 가 이미 커버 — 본 파일은 나머지 2 cap.

harness = test_abs_notional_cap.py 동형(격리: fee_edge/stop_floor OFF, abs cap OFF로 분리).
conftest 가 overhaul/observe 플래그를 delenv(코드 default 검증).
"""
from __future__ import annotations

import pytest

from config.settings import Settings
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


@pytest.fixture(autouse=True)
def _isolate_sizing(monkeypatch):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")


def _run(settings):
    broker = PaperBroker(settings)
    ex = Executor(settings, broker, RiskEngine(settings))
    ctx = RiskContext(
        equity=broker.cash_balance, open_positions=broker.positions,
        mark_prices={"BTCUSDT": 100.0},
    )
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=95.0,
        take_profit_1=105.0, take_profit_2=110.0, reason="t", analysis_score=85,  # A+ → 10x
    )
    report = ex.execute_signal(sig, ctx)
    return broker, report


def test_baseline_risk_binding(tmp_path):
    """cap 전부 loose → risk-binding 30 (test_abs_notional_cap 와 동일 baseline)."""
    s = Settings(paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0).validate()
    broker, report = _run(s)
    assert report.status == "filled"
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(30.0)


def test_per_order_notional_cap_binds(tmp_path):
    """per-order cap = equity×max_order_notional_pct×leverage. 0.01×10x → notional 1000 → qty 10."""
    s = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0,
        max_order_notional_pct=0.01,
    ).validate()
    broker, report = _run(s)
    assert report.status == "filled"
    qty = broker.positions["BTCUSDT"].quantity
    assert qty == pytest.approx(10.0)               # 10000×0.01×10/100
    assert qty * 100.0 <= 10000 * 0.01 * 10 + 1e-6   # notional ≤ equity×pct×lev


def test_single_symbol_cap_blocks_not_clips(tmp_path):
    """⚠️ PIN(현재 동작 고정) — single-symbol cap 은 binding 시 *클립 안 하고 BLOCK*.

    발견(R0 pin): per-order/abs cap 은 _position_size 에서 size 를 clip 한 뒤 fill 하지만, single-symbol
    cap 은 _position_size 에 *없고*(plan R4-5 비대칭) RiskEngine._evaluate_entry 검증측에서만 잡혀
    'single_symbol_concentration_cap' reason 으로 **주문 자체를 reject**한다. risk-binding qty(30, margin
    300)가 single_cap(equity×0.02=200) 초과 → blocked.

    리팩터 R4-5(single-symbol 도 _position_size 에 적용=clip)가 이 동작을 *의도적으로* 바꾸면 본 테스트
    갱신(그때 clip-and-fill 로). 그 전까지 현재 behavior 보존 회귀.
    """
    s = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0,
        max_single_symbol_pct=0.02,
    ).validate()
    broker, report = _run(s)
    assert report.status == "blocked"            # clip 아님 — reject
    assert "BTCUSDT" not in broker.positions     # 미체결


def test_caps_never_increase_size(tmp_path):
    """loose cap(0.99) → risk-binding 30 유지(cap 은 min, 키우지 않음)."""
    s = Settings(
        paper_order_log=tmp_path / "o.jsonl", max_abs_notional_pct=0.0,
        max_order_notional_pct=0.99, max_single_symbol_pct=0.99,
    ).validate()
    broker, _ = _run(s)
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(30.0)
