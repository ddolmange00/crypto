"""IMP-326 (#9) price_metrics — bps 공식 SSOT 값보존 + 안전."""
import pytest
from engine.execute.execution.price_metrics import fill_vs_trigger_bps, adverse_slippage_bps


def test_fill_vs_trigger_matches_legacy():
    for fp, tp in [(101.0, 100.0), (99.5, 100.0), (100.0, 100.0), (50000.0, 49950.0)]:
        assert fill_vs_trigger_bps(fp, tp) == (fp / tp - 1.0) * 10_000.0


def test_fill_vs_trigger_guards():
    assert fill_vs_trigger_bps(100.0, None) is None
    assert fill_vs_trigger_bps(100.0, 0.0) is None
    assert fill_vs_trigger_bps(100.0, -5.0) is None
    assert fill_vs_trigger_bps(float("nan"), 100.0) is None
    assert fill_vs_trigger_bps(float("inf"), 100.0) is None


def test_adverse_slippage_side_aware_and_clamp():
    # BUY: fill>ref = adverse(+), fill<ref = 유리(0클램프)
    assert adverse_slippage_bps(100.5, 100.0, "BUY") == pytest.approx(50.0)
    assert adverse_slippage_bps(99.5, 100.0, "BUY") == 0.0
    # SELL mirror
    assert adverse_slippage_bps(99.5, 100.0, "SELL") == pytest.approx(50.0)
    assert adverse_slippage_bps(100.5, 100.0, "SELL") == 0.0


def test_adverse_slippage_orderside_enum():
    from engine.execute.execution.base import OrderSide
    assert adverse_slippage_bps(100.5, 100.0, OrderSide.BUY) == pytest.approx(50.0)
    assert adverse_slippage_bps(99.5, 100.0, OrderSide.SELL) == pytest.approx(50.0)


def test_adverse_slippage_guards():
    assert adverse_slippage_bps(100.0, 0.0, "BUY") == 0.0
    assert adverse_slippage_bps(100.0, -1.0, "BUY") == 0.0
    assert adverse_slippage_bps(float("nan"), 100.0, "BUY") == 0.0
