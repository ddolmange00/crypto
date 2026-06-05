"""IMP-066: Drawdown Damper — consecutive-loss size attenuation."""
from __future__ import annotations

import pytest

from engine.risk.drawdown_damper import (
    DEFAULT_SCHEDULE,
    get_schedule,
    get_size_multiplier,
    is_enabled,
)


# ── env toggle ────────────────────────────────────────────────────────

def test_default_disabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", raising=False)
    assert is_enabled() is False


@pytest.mark.parametrize("val", ["1", "true", "on", "yes"])
def test_enabled_truthy(monkeypatch, val):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", val)
    assert is_enabled() is True


# ── schedule parsing ─────────────────────────────────────────────────

def test_default_schedule(monkeypatch):
    monkeypatch.delenv("CRYPTO_DRAWDOWN_DAMPER_SCHEDULE", raising=False)
    assert get_schedule() == DEFAULT_SCHEDULE


def test_custom_schedule(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_SCHEDULE", "1.0,0.8,0.6,0.4")
    assert get_schedule() == [1.0, 0.8, 0.6, 0.4]


def test_invalid_schedule_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_SCHEDULE", "abc,xyz")
    assert get_schedule() == DEFAULT_SCHEDULE


def test_schedule_clamps_out_of_range(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_SCHEDULE", "1.5,-0.3,0.5")
    assert get_schedule() == [1.0, 0.0, 0.5]


# ── get_size_multiplier ──────────────────────────────────────────────

def test_disabled_returns_one_regardless(monkeypatch):
    monkeypatch.delenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", raising=False)
    for n in (0, 1, 2, 3, 4, 5, 10):
        assert get_size_multiplier(n) == 1.0


def test_default_schedule_values(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    assert get_size_multiplier(0) == 1.0
    assert get_size_multiplier(1) == 1.0
    assert get_size_multiplier(2) == 0.75
    assert get_size_multiplier(3) == 0.50
    assert get_size_multiplier(4) == 0.25


def test_long_streak_clamps_to_last(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    assert get_size_multiplier(10) == 0.25  # clamps to last slot


def test_negative_input_returns_one(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    assert get_size_multiplier(-1) == 1.0


def test_custom_schedule_applied(monkeypatch):
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_SCHEDULE", "1.0,0.9,0.7")
    assert get_size_multiplier(0) == 1.0
    assert get_size_multiplier(1) == 0.9
    assert get_size_multiplier(2) == 0.7
    assert get_size_multiplier(99) == 0.7
