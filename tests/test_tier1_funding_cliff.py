"""Tier 1 Funding cliff contrarian — unit tests."""

from __future__ import annotations

import pytest

from trade.strategy.engines.tier1_funding_cliff import (
    MarkPriceEvent,
    Tier1FundingCliffSignal,
)


def _evt(
    rate: float,
    *,
    mark: float = 50_000.0,
    ts_ms: int = 1_000_000,
    next_funding_ts_ms: int = 1_000_000 + 60_000,
) -> MarkPriceEvent:
    return MarkPriceEvent(
        symbol="BTCUSDT",
        mark_price=mark,
        funding_rate=rate,
        next_funding_ts_ms=next_funding_ts_ms,
        ts_ms=ts_ms,
    )


def test_long_cliff_negative_rate_fires_long():
    """Negative rate (shorts pay) → contrarian LONG."""
    sig = Tier1FundingCliffSignal(
        threshold=0.0005, pre_settlement_sec=600, tp_pct=0.006, sl_pct=0.004,
    )
    # 60s to settlement, rate -0.0008 (below -0.0005 threshold)
    ts = sig.evaluate(_evt(-0.0008))
    assert ts is not None
    assert ts.side == "long"
    assert ts.take_profit_1 == pytest.approx(50_000.0 * 1.006)
    assert ts.stop_loss == pytest.approx(50_000.0 * 0.996)
    assert ts.engine_name == "Tier1FundingCliff"


def test_short_cliff_positive_rate_fires_short():
    """Positive rate (longs pay) → contrarian SHORT."""
    sig = Tier1FundingCliffSignal(threshold=0.0005, pre_settlement_sec=600)
    ts = sig.evaluate(_evt(+0.0010))
    assert ts is not None
    assert ts.side == "short"


def test_below_threshold_no_signal():
    sig = Tier1FundingCliffSignal(threshold=0.0005, pre_settlement_sec=600)
    assert sig.evaluate(_evt(+0.0003)) is None
    assert sig.evaluate(_evt(-0.0001)) is None


def test_too_far_from_settlement_no_signal():
    """Cliff present but settlement > 10 min away → skip."""
    sig = Tier1FundingCliffSignal(threshold=0.0005, pre_settlement_sec=600)
    # 1500s to settlement
    evt = _evt(+0.0010, ts_ms=0, next_funding_ts_ms=1_500_000)
    assert sig.evaluate(evt) is None


def test_settlement_already_passed_no_signal():
    """next_funding_ts < event ts → skip (negative time-to-settle)."""
    sig = Tier1FundingCliffSignal(threshold=0.0005, pre_settlement_sec=600)
    evt = _evt(+0.0010, ts_ms=2_000_000, next_funding_ts_ms=1_999_000)
    assert sig.evaluate(evt) is None


def test_invalid_mark_price_no_signal():
    sig = Tier1FundingCliffSignal(threshold=0.0005, pre_settlement_sec=600)
    assert sig.evaluate(_evt(+0.0010, mark=0.0)) is None
    assert sig.evaluate(_evt(+0.0010, mark=-100.0)) is None
