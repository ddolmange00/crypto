"""Tier 1 OBI extreme + TFI confluence — unit tests."""

from __future__ import annotations

import pytest

from trade.strategy.engines.tier1_obi_extreme import (
    DepthEvent,
    Tier1OBIExtremeSignal,
    TradeFlowSample,
)


def _depth(obi: float, ts_ms: int = 1_000_000, mid: float = 50_000.0) -> DepthEvent:
    return DepthEvent(symbol="BTCUSDT", obi=obi, mid_price=mid, ts_ms=ts_ms)


def _tfi(tfi: float, ts_ms: int = 1_000_000) -> TradeFlowSample:
    return TradeFlowSample(symbol="BTCUSDT", tfi=tfi, ts_ms=ts_ms)


def test_obi_tfi_long_confluence_fires():
    sig = Tier1OBIExtremeSignal(
        threshold=0.5, tfi_max_age_ms=500, tp_pct=0.007, sl_pct=0.004,
    )
    sig.on_trade_flow(_tfi(+0.4, ts_ms=1_000_000))
    ts = sig.evaluate(_depth(+0.6, ts_ms=1_000_300))
    assert ts is not None
    assert ts.side == "long"
    assert ts.entry_price == 50_000.0
    assert ts.take_profit_1 == pytest.approx(50_000.0 * 1.007)
    assert ts.stop_loss == pytest.approx(50_000.0 * 0.996)
    assert ts.engine_name == "Tier1OBIExtreme"


def test_obi_tfi_short_confluence_fires():
    sig = Tier1OBIExtremeSignal(threshold=0.5, tfi_max_age_ms=500)
    sig.on_trade_flow(_tfi(-0.3, ts_ms=1_000_000))
    ts = sig.evaluate(_depth(-0.7, ts_ms=1_000_200))
    assert ts is not None
    assert ts.side == "short"


def test_obi_alone_blocked_without_tfi():
    """OBI extreme but no TFI sample → no signal."""
    sig = Tier1OBIExtremeSignal(threshold=0.5)
    assert sig.evaluate(_depth(+0.8)) is None


def test_obi_tfi_disagree_blocked():
    """OBI long, TFI short → no signal (academic rule)."""
    sig = Tier1OBIExtremeSignal(threshold=0.5, tfi_max_age_ms=500)
    sig.on_trade_flow(_tfi(-0.4, ts_ms=1_000_000))
    assert sig.evaluate(_depth(+0.7, ts_ms=1_000_200)) is None


def test_obi_below_threshold_blocked():
    sig = Tier1OBIExtremeSignal(threshold=0.5, tfi_max_age_ms=500)
    sig.on_trade_flow(_tfi(+0.5, ts_ms=1_000_000))
    assert sig.evaluate(_depth(+0.3, ts_ms=1_000_200)) is None


def test_tfi_too_stale_blocked():
    sig = Tier1OBIExtremeSignal(threshold=0.5, tfi_max_age_ms=500)
    sig.on_trade_flow(_tfi(+0.4, ts_ms=1_000_000))
    # 1000 ms gap > 500 ms tfi_max_age_ms
    assert sig.evaluate(_depth(+0.8, ts_ms=1_001_000)) is None
