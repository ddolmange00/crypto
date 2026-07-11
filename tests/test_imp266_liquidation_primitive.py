"""Step 2 심화 배치5 — liquidation-recover primitive (LiquidationRecover) tests."""
from __future__ import annotations

from trade.strategy.engines.setup_primitives import liquidation_recover_conditions
from engine.decide.signal.engine_profile import (
    extract_condition_evidence,
    get_profile,
    weighted_condition_strength,
)
from engine.execute.execution.setup_quality_gate import has_verified_profile
from trade.strategy.engines.trend_pullback import TradeSignal


def test_liq_strong():
    out = liquidation_recover_conditions(
        liq_magnitude=2_000_000, threshold=1_000_000, sweep_depth=10, recovery=10, atr=10
    )
    assert out["liq_magnitude"] == 1.0
    assert out["sweep_depth"] == 1.0
    assert out["recovery_strength"] == 1.0


def test_liq_threshold_anchor():
    out = liquidation_recover_conditions(
        liq_magnitude=1_000_000, threshold=1_000_000, sweep_depth=5, recovery=5, atr=10
    )
    assert out["liq_magnitude"] == 0.5      # 임계 → 0.5
    assert out["sweep_depth"] == 0.5


def test_liq_edge_and_negative_safe():
    e = liquidation_recover_conditions(
        liq_magnitude=5, threshold=0, sweep_depth=5, recovery=5, atr=0
    )
    assert e["liq_magnitude"] == 0.5        # threshold 0 → 중립
    assert e["sweep_depth"] == 0.0          # atr 0 → 0
    assert e["recovery_strength"] == 0.0
    n = liquidation_recover_conditions(
        liq_magnitude=2_000_000, threshold=1_000_000, sweep_depth=-3, recovery=-3, atr=10
    )
    assert n["sweep_depth"] == 0.0          # 음수 방어
    assert n["recovery_strength"] == 0.0
    assert all(0.0 <= v <= 1.0 for v in {**e, **n}.values())


def test_liq_profile_registered_and_verified():
    p = get_profile("LiquidationRecover")
    assert p.name == "LiquidationRecover"
    assert set(p.key_conditions) == {"liq_magnitude", "sweep_depth", "recovery_strength"}
    assert has_verified_profile("LiquidationRecover") is True


def test_liq_emitted_priority_and_neutral():
    conds = {"liq_magnitude": 1.0, "sweep_depth": 0.7, "recovery_strength": 0.4}
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.0,
        take_profit_1=102.0, take_profit_2=104.0, reason="x",
        engine_name="LiquidationRecover", setup_conditions=conds,
    )
    ev = extract_condition_evidence("LiquidationRecover", None, sig)
    assert ev == conds
    assert abs(weighted_condition_strength("LiquidationRecover", ev) - (2.1 / 3)) < 1e-3
    sig2 = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.0,
        take_profit_1=102.0, take_profit_2=104.0, reason="x", engine_name="LiquidationRecover",
    )
    assert extract_condition_evidence("LiquidationRecover", None, sig2) == {}
