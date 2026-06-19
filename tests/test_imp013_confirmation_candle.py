"""IMP-013: confirmation-candle gate — false-breakout filter."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from engine.execute.execution import confirmation_candle as cc


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    cc.reset()
    monkeypatch.delenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", raising=False)
    yield
    cc.reset()


def _bar(ts):
    return SimpleNamespace(timestamp=ts)


def _snap(symbol, last_ts):
    return SimpleNamespace(symbol=symbol, candles_15m=[_bar(last_ts)])


def _sig(symbol="BTCUSDT", side="long"):
    return SimpleNamespace(symbol=symbol, side=side)


_T0 = datetime(2026, 5, 23, 12, 0, 0, tzinfo=timezone.utc)
_T1 = _T0 + timedelta(minutes=15)
_T2 = _T0 + timedelta(minutes=30)


# ── enable gate ──────────────────────────────────────────────────────

def test_disabled_always_allows():
    # default OFF → always True regardless of cache state.
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is True
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is True


# ── core gating ──────────────────────────────────────────────────────

def test_first_sighting_defers(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is False


def test_same_bar_keeps_deferring(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is False
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is False
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is False


def test_new_bar_after_first_sighting_passes(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T0)) is False
    # Next 15m bar arrives → confirmation.
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T1)) is True


def test_after_pass_resets_state(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    cc.evaluate(_sig(), _snap("BTCUSDT", _T0))
    cc.evaluate(_sig(), _snap("BTCUSDT", _T1))  # passes
    # Next signal on T2 should defer again (fresh first sighting).
    assert cc.evaluate(_sig(), _snap("BTCUSDT", _T2)) is False


def test_per_symbol_side_isolation(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    cc.evaluate(_sig("BTCUSDT", "long"), _snap("BTCUSDT", _T0))
    # ETHUSDT long is independent.
    assert cc.evaluate(_sig("ETHUSDT", "long"), _snap("ETHUSDT", _T0)) is False
    # BTC short is independent of BTC long.
    assert cc.evaluate(_sig("BTCUSDT", "short"), _snap("BTCUSDT", _T0)) is False


# ── permissive defaults ──────────────────────────────────────────────

def test_no_candles_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    snap = SimpleNamespace(symbol="BTCUSDT", candles_15m=[])
    assert cc.evaluate(_sig(), snap) is True


def test_no_timestamp_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    snap = SimpleNamespace(symbol="BTCUSDT", candles_15m=[SimpleNamespace(timestamp=None)])
    assert cc.evaluate(_sig(), snap) is True


def test_unknown_side_allows(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONFIRMATION_CANDLE_ENABLED", "1")
    sig = SimpleNamespace(symbol="BTCUSDT", side="???")
    assert cc.evaluate(sig, _snap("BTCUSDT", _T0)) is True
