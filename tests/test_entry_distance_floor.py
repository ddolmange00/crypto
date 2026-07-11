from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.execute.execution.entry_distance_floor import enforce_entry_distance_floor
from trade.strategy.engines.trend_pullback import TradeSignal


def _settings(fee_rate: float = 0.0004, slippage_bps: float = 1.0):
    return SimpleNamespace(fee_rate=fee_rate, slippage_bps=slippage_bps)


def _signal(
    *,
    side: str = "long",
    entry: float = 100.0,
    stop_loss: float = 99.9,
    tp1: float = 100.1,
    tp2: float = 100.2,
) -> TradeSignal:
    return TradeSignal(
        symbol="BTCUSDT",
        side=side,
        entry_price=entry,
        stop_loss=stop_loss,
        take_profit_1=tp1,
        take_profit_2=tp2,
        reason="test",
        engine_name="Day5m",
    )


def test_entry_distance_floor_expands_tight_long_levels(monkeypatch):
    monkeypatch.delenv("CRYPTO_ENTRY_DISTANCE_FLOOR_ENABLED", raising=False)

    sig = _signal()
    out, meta = enforce_entry_distance_floor(sig, settings=_settings())

    assert out is not sig
    assert meta["applied"] is True
    assert set(meta["flags"]) == {"sl_floor", "tp1_floor", "tp2_floor"}
    assert out.stop_loss == pytest.approx(99.8)
    assert out.take_profit_1 == pytest.approx(100.3)
    assert out.take_profit_2 == pytest.approx(100.45)
    assert out.stop_loss < out.entry_price < out.take_profit_1 < out.take_profit_2


def test_entry_distance_floor_expands_tight_short_levels(monkeypatch):
    monkeypatch.delenv("CRYPTO_ENTRY_DISTANCE_FLOOR_ENABLED", raising=False)

    sig = _signal(side="short", stop_loss=100.1, tp1=99.9, tp2=99.8)
    out, meta = enforce_entry_distance_floor(sig, settings=_settings())

    assert out is not sig
    assert meta["applied"] is True
    assert set(meta["flags"]) == {"sl_floor", "tp1_floor", "tp2_floor"}
    assert out.stop_loss == pytest.approx(100.2)
    assert out.take_profit_1 == pytest.approx(99.7)
    assert out.take_profit_2 == pytest.approx(99.55)
    assert out.take_profit_2 < out.take_profit_1 < out.entry_price < out.stop_loss


def test_entry_distance_floor_keeps_wide_levels(monkeypatch):
    monkeypatch.delenv("CRYPTO_ENTRY_DISTANCE_FLOOR_ENABLED", raising=False)

    sig = _signal(stop_loss=99.0, tp1=101.0, tp2=102.0)
    out, meta = enforce_entry_distance_floor(sig, settings=_settings())

    assert out is sig
    assert meta["applied"] is False
    assert meta["reason"] == "no_change"


def test_entry_distance_floor_can_be_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_DISTANCE_FLOOR_ENABLED", "0")

    sig = _signal()
    out, meta = enforce_entry_distance_floor(sig, settings=_settings())

    assert out is sig
    assert meta["applied"] is False
    assert meta["reason"] == "disabled"


def test_entry_distance_floor_preserves_inverted_levels(monkeypatch):
    monkeypatch.delenv("CRYPTO_ENTRY_DISTANCE_FLOOR_ENABLED", raising=False)

    sig = _signal(stop_loss=100.1, tp1=100.2, tp2=100.3)
    out, meta = enforce_entry_distance_floor(sig, settings=_settings())

    assert out is sig
    assert meta["applied"] is False
    assert meta["reason"] == "inverted_levels"
