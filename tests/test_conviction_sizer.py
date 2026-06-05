"""tests/test_conviction_sizer.py — L2 ConvictionSizer (여러 근거→비중/배율).

default OFF no-op + 활성 시 conviction→size/leverage 매핑 + clamp.
"""
from __future__ import annotations

from engine.execution.conviction_sizer import (
    conviction_leverage_bonus,
    conviction_size_multiplier,
    conviction_sizing_enabled,
)


# ─────────────────────────────────────────────────────────────────────────────
# default OFF — no-op
# ─────────────────────────────────────────────────────────────────────────────
def test_disabled_is_noop(monkeypatch):
    monkeypatch.delenv("CRYPTO_CONVICTION_SIZING_ENABLED", raising=False)
    assert conviction_sizing_enabled() is False
    assert conviction_size_multiplier(2.0) == 1.0
    assert conviction_leverage_bonus(5.0) == 0


def test_none_conviction_noop(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONVICTION_SIZING_ENABLED", "1")
    assert conviction_size_multiplier(None) == 1.0
    assert conviction_leverage_bonus(None) == 0


# ─────────────────────────────────────────────────────────────────────────────
# 활성 — size 배수 매핑
# ─────────────────────────────────────────────────────────────────────────────
def _on(monkeypatch):
    monkeypatch.setenv("CRYPTO_CONVICTION_SIZING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CONVICTION_REF", "1.0")
    monkeypatch.setenv("CRYPTO_CONVICTION_SIZE_MIN", "0.7")
    monkeypatch.setenv("CRYPTO_CONVICTION_SIZE_MAX", "1.5")


def test_size_mult_at_ref_is_1(monkeypatch):
    _on(monkeypatch)
    assert conviction_size_multiplier(1.0) == 1.0


def test_size_mult_zero_is_min(monkeypatch):
    _on(monkeypatch)
    assert conviction_size_multiplier(0.0) == 0.7


def test_size_mult_double_ref_is_max(monkeypatch):
    _on(monkeypatch)
    assert conviction_size_multiplier(2.0) == 1.5


def test_size_mult_monotonic_and_clamped(monkeypatch):
    _on(monkeypatch)
    assert conviction_size_multiplier(0.5) < conviction_size_multiplier(1.0) < conviction_size_multiplier(1.5)
    assert conviction_size_multiplier(10.0) == 1.5  # clamp max
    assert conviction_size_multiplier(0.0) == 0.7   # clamp min


# ─────────────────────────────────────────────────────────────────────────────
# 활성 — leverage 보너스 (고확신 차등)
# ─────────────────────────────────────────────────────────────────────────────
def test_leverage_bonus_tiers(monkeypatch):
    _on(monkeypatch)
    assert conviction_leverage_bonus(1.0) == 0     # ref
    assert conviction_leverage_bonus(1.5) == 1     # 1.5×ref
    assert conviction_leverage_bonus(2.0) == 2     # 2×ref
    assert conviction_leverage_bonus(3.0) == 2     # cap
