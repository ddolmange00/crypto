"""IMP-012: grade-based sizing differential."""
from __future__ import annotations

import pytest

from engine.execute.execution.grade_sizing import (
    DEFAULT_A,
    DEFAULT_A_PLUS,
    DEFAULT_B,
    get_multiplier,
    is_enabled,
)
from engine.decide.signal.grade import GRADE_A, GRADE_A_PLUS, GRADE_B, GRADE_C


def test_default_enabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_GRADE_SIZING_ENABLED", raising=False)
    assert is_enabled() is True
    assert get_multiplier(GRADE_A_PLUS) == DEFAULT_A_PLUS
    assert get_multiplier(GRADE_A) == DEFAULT_A
    assert get_multiplier(GRADE_B) == DEFAULT_B


def test_explicit_disabled_returns_one(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "0")
    assert is_enabled() is False
    assert get_multiplier(GRADE_A_PLUS) == 1.0


def test_enabled_default_schedule(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    assert get_multiplier(GRADE_A_PLUS) == DEFAULT_A_PLUS
    assert get_multiplier(GRADE_A) == DEFAULT_A
    assert get_multiplier(GRADE_B) == DEFAULT_B


def test_grade_c_scout(monkeypatch):
    # P1a(2026-06-29): C=scout 소액 진입(구 0.0=차단 폐기). 기본 0.25, env 롤백 가능.
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_GRADE_SIZE_SCOUT", raising=False)
    assert get_multiplier(GRADE_C) == 0.25
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_SCOUT", "0")   # 비상 롤백 = qty 0(≈차단)
    assert get_multiplier(GRADE_C) == 0.0


def test_unknown_grade_one(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    assert get_multiplier("zzz") == 1.0
    assert get_multiplier(None) == 1.0
    assert get_multiplier("") == 1.0


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_A_PLUS", "1.5")
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_A", "0.9")
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_B", "0.5")
    assert get_multiplier(GRADE_A_PLUS) == 1.5
    assert get_multiplier(GRADE_A) == 0.9
    assert get_multiplier(GRADE_B) == 0.5


def test_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_A_PLUS", "bogus")
    assert get_multiplier(GRADE_A_PLUS) == DEFAULT_A_PLUS


def test_soft_cap_two_x(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_A_PLUS", "5.0")
    # Hard ceiling guards misconfig.
    assert get_multiplier(GRADE_A_PLUS) == 2.0


def test_negative_env_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_GRADE_SIZE_A_PLUS", "-1.0")
    assert get_multiplier(GRADE_A_PLUS) == DEFAULT_A_PLUS
