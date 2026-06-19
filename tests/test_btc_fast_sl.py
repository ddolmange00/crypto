"""Tests for Phase 2C-B BTC fast SL policy."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from engine.execute.execution.base import PositionSide
from engine.execute.execution.btc_fast_sl import apply_btc_fast_sl


@dataclass
class _Pos:
    symbol: str = "BTCUSDT"
    side: PositionSide = PositionSide.LONG
    entry_price: float = 65000.0
    stop_loss: float = 64000.0
    initial_stop_loss: float = 64000.0
    tp1_hit: bool = False
    regime_changed: bool = False


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_BTC_FAST_SL_ENABLED", raising=False)
    pos = _Pos(regime_changed=True)
    out = apply_btc_fast_sl(pos, mark=65000.0, atr=200.0)
    assert out.applied is False
    assert out.reason == "disabled"
    assert pos.stop_loss == 64000.0


def test_regime_change_tightens_long_stop(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ATR_MULT", "0.8")
    pos = _Pos(regime_changed=True)
    out = apply_btc_fast_sl(pos, mark=65000.0, atr=250.0)
    assert out.applied is True
    assert out.reason == "regime_change"
    assert pos.stop_loss == pytest.approx(64800.0)


def test_profit_r_trigger_tightens_without_regime_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_TRIGGER_R", "0.3")
    pos = _Pos()
    out = apply_btc_fast_sl(pos, mark=65400.0, atr=200.0)
    assert out.applied is True
    assert out.reason == "fast_profit_r"
    assert pos.stop_loss == pytest.approx(65240.0)


def test_short_stop_only_moves_down(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    pos = _Pos(side=PositionSide.SHORT, stop_loss=66000.0, initial_stop_loss=66000.0)
    out = apply_btc_fast_sl(pos, mark=64600.0, atr=250.0)
    assert out.applied is True
    assert pos.stop_loss == pytest.approx(64800.0)


def test_non_btc_ignored(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    pos = _Pos(symbol="ETHUSDT", regime_changed=True)
    out = apply_btc_fast_sl(pos, mark=3500.0, atr=25.0)
    assert out.applied is False
    assert out.reason == "not_btc"


def test_never_widens_existing_stop(monkeypatch):
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "1")
    pos = _Pos(stop_loss=64900.0, initial_stop_loss=64000.0, regime_changed=True)
    out = apply_btc_fast_sl(pos, mark=65000.0, atr=250.0)
    assert out.applied is False
    assert out.reason == "no_tighten"
    assert pos.stop_loss == 64900.0
