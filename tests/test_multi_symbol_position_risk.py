"""Phase D — Multi-symbol risk constraints (concurrent cap / single-symbol pct / correlation)."""

from __future__ import annotations

import os

import pytest

from config.settings import Settings
from engine.execute.execution.base import OrderRequest, OrderSide, Position, PositionSide
from engine.risk.risk.correlation_guard import (
    get_correlation,
    is_correlated_entry_blocked,
)
from engine.risk.risk.risk_engine import RiskContext, RiskEngine


# ── Settings field defaults ─────────────────────────────────────────────

def test_settings_phase_d_defaults():
    s = Settings().validate()
    assert s.max_concurrent_positions == 5
    assert s.max_single_symbol_pct == 0.30
    assert s.correlation_block_threshold == 0.80
    # universe_tier None 이면 기존 동작 (symbols 그대로)
    assert s.universe_tier is None


def test_settings_phase_d_validate_bad_values():
    from config.settings import ConfigurationError

    with pytest.raises(ConfigurationError):
        Settings(max_single_symbol_pct=1.5).validate()
    with pytest.raises(ConfigurationError):
        Settings(correlation_block_threshold=0.0).validate()
    with pytest.raises(ConfigurationError):
        Settings(universe_tier="garbage").validate()
    with pytest.raises(ConfigurationError):
        Settings(universe_tier="custom", custom_symbols=None).validate()


# ── Max concurrent positions cap ────────────────────────────────────────

def test_max_concurrent_positions_blocks_new_symbol():
    """5 cap, 5 symbols open → 6번째 신규 symbol 차단."""
    settings = Settings(
        max_open_positions=10,
        max_concurrent_positions=5,
        max_same_direction_positions=10,
        enforce_position_count_caps=True,   # 2026-07-10: count 캡 마스터 하에서만 발동
    ).validate()
    risk = RiskEngine(settings)
    positions = {
        sym: Position(sym, 0.01, 100, 1, side=PositionSide.LONG)
        for sym in ["ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "ADAUSDT"]
    }
    context = RiskContext(
        equity=100_000,
        open_positions=positions,
        mark_prices={"BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.001,
        stop_loss=64_000,
    )
    decision = risk.evaluate_order(request, context)
    assert not decision.allowed
    assert any("max_concurrent_positions" in r for r in decision.reasons)


def test_max_concurrent_positions_allows_existing_symbol_increase():
    """기존 symbol 증액은 cap 무관."""
    settings = Settings(
        max_open_positions=10,
        max_concurrent_positions=2,
        max_same_direction_positions=10,
    ).validate()
    risk = RiskEngine(settings)
    positions = {
        "ETHUSDT": Position("ETHUSDT", 0.1, 3000, 1, side=PositionSide.LONG),
        "BTCUSDT": Position("BTCUSDT", 0.01, 65000, 1, side=PositionSide.LONG),
    }
    context = RiskContext(
        equity=100_000,
        open_positions=positions,
        mark_prices={"BTCUSDT": 65_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.001,
        stop_loss=64_000,
    )
    decision = risk.evaluate_order(request, context)
    # 기존 symbol 이라 concurrent cap 미적용. 다른 사유 없으면 allowed.
    assert all(
        "max_concurrent_positions" not in r for r in decision.reasons
    )


# ── Single symbol concentration cap ─────────────────────────────────────

def test_single_symbol_pct_blocks_oversized_notional():
    """equity 10_000 × 0.30 = 3_000. 5_000 USDT notional 진입 → 차단."""
    settings = Settings(
        max_single_symbol_pct=0.30,
        max_order_notional_pct=0.99,  # 다른 cap 으로 가리지 않게
        max_risk_per_trade_pct=0.04,
    ).validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={},
        mark_prices={"BTCUSDT": 50_000},
    )
    # 0.1 BTC × 50_000 = 5_000 USDT notional (> 30% cap of 10_000)
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.1,
        stop_loss=49_000,
    )
    decision = risk.evaluate_order(request, context)
    assert not decision.allowed
    assert any("single_symbol_concentration_cap" in r for r in decision.reasons)


def test_single_symbol_pct_allows_within_cap():
    """동일 셋업, 0.05 BTC × 50_000 = 2_500 USDT (< 30% cap)."""
    settings = Settings(
        max_single_symbol_pct=0.30,
        max_order_notional_pct=0.99,
        max_risk_per_trade_pct=0.04,
    ).validate()
    risk = RiskEngine(settings)
    context = RiskContext(
        equity=10_000,
        open_positions={},
        mark_prices={"BTCUSDT": 50_000},
    )
    request = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.05,
        stop_loss=49_000,
    )
    decision = risk.evaluate_order(request, context)
    assert all(
        "single_symbol_concentration_cap" not in r for r in decision.reasons
    )


# ── Correlation guard ───────────────────────────────────────────────────

def test_correlation_get_pair():
    rho = get_correlation("BTCUSDT", "ETHUSDT")
    assert rho is not None and rho >= 0.80
    # 자기상관
    assert get_correlation("BTCUSDT", "BTCUSDT") == 1.0
    # 역순도 동일
    assert get_correlation("ETHUSDT", "BTCUSDT") == rho


def test_correlation_guard_blocks_btc_eth_same_direction():
    positions = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 65000, 1, side=PositionSide.LONG),
    }
    blocked, why = is_correlated_entry_blocked(
        new_symbol="ETHUSDT",
        new_side="long",
        open_positions=positions,
        threshold=0.80,
    )
    assert blocked
    assert "correlated_position" in why
    assert "BTCUSDT" in why


def test_correlation_guard_allows_opposite_direction():
    """BTC LONG 보유 + ETH SHORT 진입 → 분산 효과 있으므로 허용."""
    positions = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 65000, 1, side=PositionSide.LONG),
    }
    blocked, why = is_correlated_entry_blocked(
        new_symbol="ETHUSDT",
        new_side="short",
        open_positions=positions,
        threshold=0.80,
    )
    assert not blocked


def test_correlation_guard_allows_low_corr_pair():
    """등록된 ρ < threshold → 차단 X."""
    positions = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 65000, 1, side=PositionSide.LONG),
    }
    blocked, _ = is_correlated_entry_blocked(
        new_symbol="DOGEUSDT",  # ρ=0.62
        new_side="long",
        open_positions=positions,
        threshold=0.80,
    )
    assert not blocked


def test_correlation_guard_disabled_via_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_GUARD_ENABLED", "0")
    positions = {
        "BTCUSDT": Position("BTCUSDT", 0.1, 65000, 1, side=PositionSide.LONG),
    }
    blocked, why = is_correlated_entry_blocked(
        new_symbol="ETHUSDT",
        new_side="long",
        open_positions=positions,
    )
    assert not blocked
    assert "disabled" in why


def test_risk_engine_integrates_correlation_guard():
    """RiskEngine 진입 평가 시 correlation guard 자동 적용."""
    settings = Settings(
        max_open_positions=10,
        max_concurrent_positions=10,
        max_same_direction_positions=10,
        correlation_block_threshold=0.80,
    ).validate()
    risk = RiskEngine(settings)
    positions = {
        "BTCUSDT": Position("BTCUSDT", 0.01, 65000, 1, side=PositionSide.LONG),
    }
    context = RiskContext(
        equity=100_000,
        open_positions=positions,
        mark_prices={"ETHUSDT": 3500},
    )
    request = OrderRequest(
        symbol="ETHUSDT",
        side=OrderSide.BUY,
        quantity=0.5,
        stop_loss=3400,
    )
    decision = risk.evaluate_order(request, context)
    assert not decision.allowed
    assert any("correlated_position" in r for r in decision.reasons)
