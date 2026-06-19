"""IMP-032: tier × session-aware dynamic slippage."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.slippage_model import (
    compute_slippage_bps,
    is_enabled,
    session_multiplier,
    tier_multiplier,
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in (
        "CRYPTO_DYNAMIC_SLIPPAGE_ENABLED",
        "CRYPTO_SLIPPAGE_MULT_BTC", "CRYPTO_SLIPPAGE_MULT_MAJOR",
        "CRYPTO_SLIPPAGE_MULT_SMALL", "CRYPTO_SLIPPAGE_MULT_ASIA",
        "CRYPTO_SLIPPAGE_MULT_EU", "CRYPTO_SLIPPAGE_MULT_US",
        "CRYPTO_SLIPPAGE_MULT_LATE",
    ):
        monkeypatch.delenv(k, raising=False)
    yield


# ── enable toggle ────────────────────────────────────────────────────

def test_default_enabled(monkeypatch):
    assert is_enabled() is True


@pytest.mark.parametrize("v", ["1", "true", "on", "yes"])
def test_enabled_truthy(monkeypatch, v):
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", v)
    assert is_enabled() is True


# ── tier multipliers ─────────────────────────────────────────────────

def test_tier_btc_default():
    assert tier_multiplier("BTCUSDT") == 1.0


def test_tier_major_default():
    assert tier_multiplier("ETHUSDT") == 1.5
    assert tier_multiplier("SOLUSDT") == 1.5


def test_tier_small_default():
    assert tier_multiplier("DOGEUSDT") == 3.0
    assert tier_multiplier("LINKUSDT") == 3.0


def test_tier_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_SLIPPAGE_MULT_SMALL", "5.0")
    assert tier_multiplier("DOGEUSDT") == 5.0


def test_tier_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_SLIPPAGE_MULT_BTC", "bogus")
    assert tier_multiplier("BTCUSDT") == 1.0


# ── session multipliers ──────────────────────────────────────────────

@pytest.mark.parametrize("hour,expected", [
    (0, 1.5),   # asia
    (5, 1.5),
    (7, 1.5),
    (8, 1.1),   # eu
    (11, 1.1),
    (12, 1.0),  # us
    (20, 1.0),
    (21, 1.5),  # late
    (23, 1.5),
])
def test_session_default(hour, expected):
    t = datetime(2026, 5, 23, hour, 0, 0, tzinfo=timezone.utc)
    assert session_multiplier(t) == expected


def test_session_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_SLIPPAGE_MULT_ASIA", "2.0")
    t = datetime(2026, 5, 23, 3, 0, 0, tzinfo=timezone.utc)
    assert session_multiplier(t) == 2.0


# ── compute_slippage_bps ─────────────────────────────────────────────

def test_disabled_returns_base_unchanged(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "0")
    assert compute_slippage_bps(1.0, "BTCUSDT") == 1.0
    assert compute_slippage_bps(2.5, "DOGEUSDT") == 2.5


def test_enabled_btc_us_session(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "1")
    us_noon = datetime(2026, 5, 23, 15, 0, 0, tzinfo=timezone.utc)
    # 1.0 × tier(1.0) × session(1.0) = 1.0
    assert compute_slippage_bps(1.0, "BTCUSDT", us_noon) == 1.0


def test_enabled_small_alt_asia_session(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "1")
    asia_dawn = datetime(2026, 5, 23, 3, 0, 0, tzinfo=timezone.utc)
    # 1.0 × tier(3.0) × session(1.5) = 4.5
    assert compute_slippage_bps(1.0, "DOGEUSDT", asia_dawn) == 4.5


def test_enabled_major_alt_eu_session(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "1")
    eu = datetime(2026, 5, 23, 10, 0, 0, tzinfo=timezone.utc)
    # 1.0 × tier(1.5) × session(1.1) = 1.65
    assert compute_slippage_bps(1.0, "ETHUSDT", eu) == pytest.approx(1.65)


def test_base_bps_scales_linearly(monkeypatch):
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "1")
    us = datetime(2026, 5, 23, 15, 0, 0, tzinfo=timezone.utc)
    a = compute_slippage_bps(1.0, "ETHUSDT", us)
    b = compute_slippage_bps(2.0, "ETHUSDT", us)
    assert b == pytest.approx(a * 2)
