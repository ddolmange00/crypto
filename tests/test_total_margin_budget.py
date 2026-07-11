"""총노출 증거금 예산 (max_total_margin_pct) — count 동시보유 한도 폐기 대체 (2026-07-10).

검증 대상:
  1. compute_used_margin SSOT: Σ(qty×mark/leverage), mark 폴백, 빈/None 방어
  2. RiskEngine.evaluate_order 안전망: 예산 초과 주문 차단(축소 안 거친 경로)
  3. 0=OFF no-op(기존 거동 보존)
  4. executor._position_size 축소진입: 잔여 예산만큼 size-down
"""

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, Position, PositionSide
from engine.risk.risk.risk_engine import (
    RiskContext,
    RiskEngine,
    compute_used_margin,
)


# ── 1. compute_used_margin SSOT ──────────────────────────────────────────────

def test_compute_used_margin_sums_positions_by_margin():
    positions = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 60_000, 10, PositionSide.LONG),
        "ETHUSDT": Position("ETHUSDT", 1.0, 3_000, 5, PositionSide.SHORT),
    }
    marks = {"BTCUSDT": 65_000, "ETHUSDT": 3_000}
    # BTC: 0.1×65000/10 = 650 ; ETH: 1.0×3000/5 = 600 → 1250
    assert compute_used_margin(positions, marks) == 650.0 + 600.0


def test_compute_used_margin_falls_back_to_entry_when_mark_missing():
    positions = {"BTCUSDT": Position("BTCUSDT", 0.1, 60_000, 10, PositionSide.LONG)}
    # mark 없음 → entry_price 폴백: 0.1×60000/10 = 600
    assert compute_used_margin(positions, {}) == 600.0


def test_compute_used_margin_empty_and_none_safe():
    assert compute_used_margin({}, {}) == 0.0
    assert compute_used_margin(None, None) == 0.0


# ── 2. RiskEngine 안전망 ─────────────────────────────────────────────────────

def _settings(pct):
    return Settings(max_total_margin_pct=pct).validate()


def test_total_margin_budget_blocks_over_budget():
    """기존 margin 960 + 신규 65 = 1025 > budget 1000(equity 10000×10%) → 차단."""
    risk = RiskEngine(_settings(0.10))
    ctx = RiskContext(
        equity=10_000,
        open_positions={"ETHUSDT": Position("ETHUSDT", 3.2, 3_000, 10, PositionSide.LONG)},
        mark_prices={"ETHUSDT": 3_000, "BTCUSDT": 65_000},
    )
    # 신규 BTC: 0.01×65000/10 = 65 margin (작아서 다른 캡엔 안 걸림)
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=10, stop_loss=64_000,
    )
    decision = risk.evaluate_order(request, ctx)
    assert not decision.allowed
    assert any("total_margin_budget_cap" in r for r in decision.reasons), decision.reasons


def test_total_margin_budget_allows_within_budget():
    """기존 margin 150 + 신규 65 = 215 < budget 1000 → 통과.

    ETH 숏/BTC 롱으로 방향을 엇갈려 correlation_guard(same-direction ρ) 격리 — 이 테스트는
    total_margin 예산이 예산 내에서 통과하는지만 검증.
    """
    risk = RiskEngine(_settings(0.10))
    ctx = RiskContext(
        equity=10_000,
        open_positions={"ETHUSDT": Position("ETHUSDT", 0.5, 3_000, 10, PositionSide.SHORT)},
        mark_prices={"ETHUSDT": 3_000, "BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=10, stop_loss=64_000,
    )
    decision = risk.evaluate_order(request, ctx)
    assert decision.allowed, decision.reasons
    assert not any("total_margin_budget_cap" in r for r in decision.reasons)


def test_total_margin_budget_off_is_noop():
    """max_total_margin_pct=0 → 예산 초과여도 total_margin 사유 없음(미적용)."""
    risk = RiskEngine(_settings(0.0))
    ctx = RiskContext(
        equity=10_000,
        open_positions={"ETHUSDT": Position("ETHUSDT", 3.2, 3_000, 10, PositionSide.LONG)},
        mark_prices={"ETHUSDT": 3_000, "BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=10, stop_loss=64_000,
    )
    decision = risk.evaluate_order(request, ctx)
    assert not any("total_margin_budget_cap" in r for r in decision.reasons)


def test_total_margin_budget_ignores_reduce_only():
    """청산(reduce_only)은 예산 게이트 대상 아님 — 예산 소진돼도 청산 허용."""
    risk = RiskEngine(_settings(0.01))  # budget 100, 사실상 꽉 참
    ctx = RiskContext(
        equity=10_000,
        open_positions={"BTCUSDT": Position("BTCUSDT", 0.1, 65_000, 10, PositionSide.LONG)},
        mark_prices={"BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.1,
        leverage=10, reduce_only=True,
    )
    decision = risk.evaluate_order(request, ctx)
    assert not any("total_margin_budget_cap" in r for r in decision.reasons), decision.reasons


# ── 4. executor._position_size 축소진입(size-down) ───────────────────────────

import math

import pytest

from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from trade.strategy.engines.trend_pullback import TradeSignal


def _sizing_settings(tmp_path, total_pct):
    # 다른 캡(abs/order_notional/single_symbol) 무력화 → total_margin 격리
    return Settings(
        paper_order_log=tmp_path / "o.jsonl",
        max_total_margin_pct=total_pct,
        max_abs_notional_pct=0.0,
        max_order_notional_pct=0.99,
        max_single_symbol_pct=0.99,
    ).validate()


def _btc_signal():
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=65_000, stop_loss=64_000,
        take_profit_1=67_000, take_profit_2=69_000, reason="t", analysis_score=85,
    )


def test_position_size_downsizes_to_remaining_budget(tmp_path):
    """잔여 예산(budget 50)이 risk-binding qty(0.15)의 증거금보다 작으면 잔여만큼 축소."""
    settings = _sizing_settings(tmp_path, total_pct=0.005)  # equity 10000 → budget 50
    ex = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    qty = ex._position_size(_btc_signal(), ctx, applied_leverage=10, size_multiplier=1.0)
    # remaining=50, qty_by_budget = 50×10/65000 = 0.00769...
    expected = math.floor((50 * 10 / 65_000) * 1e8) / 1e8
    assert qty == expected


def test_position_size_zero_when_budget_exhausted(tmp_path):
    """기존 포지션 증거금(1050)이 예산(1000)을 초과 → 신규 진입 0 qty."""
    settings = _sizing_settings(tmp_path, total_pct=0.10)  # budget 1000
    ex = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    ctx = RiskContext(
        equity=10_000,
        open_positions={"ETHUSDT": Position("ETHUSDT", 3.5, 3_000, 10, PositionSide.SHORT)},
        mark_prices={"ETHUSDT": 3_000, "BTCUSDT": 65_000},
    )  # ETH margin = 3.5×3000/10 = 1050 > 1000
    qty = ex._position_size(_btc_signal(), ctx, applied_leverage=10, size_multiplier=1.0)
    assert qty == 0.0


def test_position_size_off_noop_keeps_risk_binding(tmp_path):
    """max_total_margin_pct=0 → 축소 없이 risk-binding qty(0.15) 유지."""
    settings = _sizing_settings(tmp_path, total_pct=0.0)
    ex = Executor(settings, PaperBroker(settings), RiskEngine(settings))
    ctx = RiskContext(equity=10_000, open_positions={}, mark_prices={"BTCUSDT": 65_000})
    qty = ex._position_size(_btc_signal(), ctx, applied_leverage=10, size_multiplier=1.0)
    # risk_budget = 10000×0.015 = 150 ; qty_by_risk = 150/1000 = 0.15
    assert qty == pytest.approx(0.15)
