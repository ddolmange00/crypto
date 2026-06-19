"""IMP-068: rolling_correlation + correlation_guard dynamic ρ integration."""
from __future__ import annotations

import math

import pytest

from engine.risk.risk import correlation_guard as cg
from engine.risk.risk import rolling_correlation as rc


class _C:
    def __init__(self, close: float) -> None:
        self.close = close


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    rc.clear()
    monkeypatch.delenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_CORRELATION_WINDOW_DAYS", raising=False)
    yield
    rc.clear()


# ── module env toggles ────────────────────────────────────────────────

def test_dynamic_enabled_default_on():
    assert rc.is_dynamic_enabled() is True


def test_dynamic_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", "0")
    assert rc.is_dynamic_enabled() is False


def test_window_default_30():
    assert rc.get_window_days() == 30


def test_window_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_WINDOW_DAYS", "60")
    assert rc.get_window_days() == 60


def test_invalid_window_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_WINDOW_DAYS", "999")
    assert rc.get_window_days() == 30


# ── compute_correlation core ─────────────────────────────────────────

def test_compute_self_returns_one():
    assert rc.compute_correlation("BTCUSDT", "BTCUSDT") == 1.0


def test_compute_returns_none_when_cache_empty():
    assert rc.compute_correlation("BTCUSDT", "ETHUSDT") is None


def test_compute_returns_none_when_too_few_closes():
    rc.update_closes("BTCUSDT", [_C(100 + i) for i in range(10)])
    rc.update_closes("ETHUSDT", [_C(200 + i) for i in range(10)])
    assert rc.compute_correlation("BTCUSDT", "ETHUSDT") is None


def test_compute_perfect_positive_correlation():
    # Varying-magnitude walks moving in lockstep → ρ = 1.0.
    import random
    random.seed(1)
    steps = [random.uniform(-0.05, 0.05) for _ in range(60)]
    closes_a, closes_b = [100.0], [200.0]
    for s in steps:
        closes_a.append(closes_a[-1] * (1 + s))
        closes_b.append(closes_b[-1] * (1 + s))  # identical step
    rc.update_closes("BTCUSDT", [_C(c) for c in closes_a])
    rc.update_closes("ETHUSDT", [_C(c) for c in closes_b])
    rho = rc.compute_correlation("BTCUSDT", "ETHUSDT")
    assert rho is not None
    assert rho == pytest.approx(1.0, abs=1e-9)


def test_compute_perfect_negative_correlation():
    # Mirrored steps → ρ = -1.0.
    import random
    random.seed(2)
    steps = [random.uniform(-0.05, 0.05) for _ in range(60)]
    closes_a, closes_b = [100.0], [100.0]
    for s in steps:
        closes_a.append(closes_a[-1] * (1 + s))
        closes_b.append(closes_b[-1] * (1 - s))  # mirrored
    rc.update_closes("BTCUSDT", [_C(c) for c in closes_a])
    rc.update_closes("ETHUSDT", [_C(c) for c in closes_b])
    rho = rc.compute_correlation("BTCUSDT", "ETHUSDT")
    assert rho is not None
    assert rho < -0.95  # near-perfect negative (not exactly -1 due to (1+s) vs (1-s) asymmetry)


def test_compute_zero_variance_returns_none():
    rc.update_closes("BTCUSDT", [_C(100.0) for _ in range(60)])
    rc.update_closes("ETHUSDT", [_C(200.0) for _ in range(60)])
    assert rc.compute_correlation("BTCUSDT", "ETHUSDT") is None


def test_update_invalidates_cache():
    closes_a = [100.0 * (1.01 ** i) for i in range(60)]
    closes_b = [100.0 * (1.01 ** i) for i in range(60)]
    rc.update_closes("BTCUSDT", [_C(c) for c in closes_a])
    rc.update_closes("ETHUSDT", [_C(c) for c in closes_b])
    rho1 = rc.compute_correlation("BTCUSDT", "ETHUSDT")
    # New closes for ETH → cache invalidated → recompute.
    rc.update_closes("ETHUSDT", [_C(c * 0.99 ** i) for i, c in enumerate(closes_b)])
    rho2 = rc.compute_correlation("BTCUSDT", "ETHUSDT")
    assert rho1 != rho2


# ── correlation_guard ↔ rolling_correlation integration ──────────────

def test_get_correlation_uses_dynamic_when_cache_warm(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", "1")
    # Static would return 0.82 for ETH-SOL. Make dynamic return -0.30.
    closes_eth = [200.0 * (1.01 ** i) for i in range(60)]
    closes_sol = [50.0 * (0.99 ** i) for i in range(60)]
    rc.update_closes("ETHUSDT", [_C(c) for c in closes_eth])
    rc.update_closes("SOLUSDT", [_C(c) for c in closes_sol])
    rho = cg.get_correlation("ETHUSDT", "SOLUSDT")
    assert rho is not None
    assert rho < 0  # dynamic, not the static 0.82


def test_get_correlation_falls_back_to_static_when_cache_cold(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", "1")
    # Cache is empty (autouse cleared it).
    rho = cg.get_correlation("BTCUSDT", "ETHUSDT")
    assert rho == 0.85  # static fallback


def test_get_correlation_dynamic_off_uses_static(monkeypatch):
    monkeypatch.setenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", "0")
    # Even with warm cache, static used.
    closes_eth = [200.0 * (1.01 ** i) for i in range(60)]
    closes_sol = [50.0 * (0.99 ** i) for i in range(60)]
    rc.update_closes("ETHUSDT", [_C(c) for c in closes_eth])
    rc.update_closes("SOLUSDT", [_C(c) for c in closes_sol])
    rho = cg.get_correlation("ETHUSDT", "SOLUSDT")
    assert rho == 0.82  # static value preserved


def test_eth_sol_dynamic_can_unblock(monkeypatch):
    """Confirms user-reported issue: static ρ=0.82 always blocks ETH-SOL.
    Dynamic ρ from real-time daily candles can drop below threshold."""
    monkeypatch.setenv("CRYPTO_CORRELATION_DYNAMIC_ENABLED", "1")
    # Choppy uncorrelated random walks.
    import random
    random.seed(42)
    closes_eth = [200.0]
    closes_sol = [50.0]
    for _ in range(60):
        closes_eth.append(closes_eth[-1] * (1 + random.uniform(-0.05, 0.05)))
        closes_sol.append(closes_sol[-1] * (1 + random.uniform(-0.05, 0.05)))
    rc.update_closes("ETHUSDT", [_C(c) for c in closes_eth])
    rc.update_closes("SOLUSDT", [_C(c) for c in closes_sol])
    rho = cg.get_correlation("ETHUSDT", "SOLUSDT")
    # Uncorrelated random walks: |ρ| should be small (well under 0.80 threshold).
    assert rho is not None
    assert abs(rho) < 0.80
