"""IMP-066: Drawdown Damper — consecutive-loss size attenuation."""
from __future__ import annotations

import pytest

from engine.risk.risk.drawdown_damper import (
    DEFAULT_SCHEDULE,
    dd_taper_enabled,
    get_dd_factor,
    get_dd_taper_params,
    get_schedule,
    get_size_multiplier,
    is_enabled,
)


# ── env toggle ────────────────────────────────────────────────────────

def test_default_enabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", raising=False)
    assert is_enabled() is True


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
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "0")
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


# ── P3-⑤: DD → 사이징 taper (get_dd_factor) ──────────────────────────

@pytest.fixture(autouse=True)
def _clear_dd_taper_env(monkeypatch):
    for key in (
        "CRYPTO_DD_SIZE_TAPER_ENABLED",
        "CRYPTO_DD_TAPER_START",
        "CRYPTO_DD_TAPER_FULL",
        "CRYPTO_DD_TAPER_FLOOR",
    ):
        monkeypatch.delenv(key, raising=False)


def test_dd_taper_default_params():
    assert get_dd_taper_params() == (0.05, 0.15, 0.25)


def test_dd_taper_default_enabled():
    assert dd_taper_enabled() is True


# (i) taper 곡선 경계: start 미만=1.0 · full 이상=floor · 중간 선형
def test_dd_factor_below_start_is_one():
    assert get_dd_factor(0.0) == 1.0
    assert get_dd_factor(0.04) == 1.0
    assert get_dd_factor(0.05) == 1.0  # 경계 == start → 감쇠 없음


def test_dd_factor_at_and_above_full_is_floor():
    assert get_dd_factor(0.15) == pytest.approx(0.25)   # == full
    assert get_dd_factor(0.30) == pytest.approx(0.25)   # > full → clamp floor


def test_dd_factor_midpoint_linear():
    # dd=0.10 → frac=(0.10-0.05)/(0.15-0.05)=0.5 → 1 - 0.75*0.5 = 0.625
    assert get_dd_factor(0.10) == pytest.approx(0.625)


def test_dd_factor_none_fail_open():
    # (v) monitor 미가동/peak 미형성 → None → 1.0
    assert get_dd_factor(None) == 1.0


def test_dd_factor_negative_fail_open():
    assert get_dd_factor(-0.05) == 1.0


def test_dd_factor_disabled_returns_one(monkeypatch):
    # (iv) env=0 → 구 거동(dd_factor 항상 1.0)
    monkeypatch.setenv("CRYPTO_DD_SIZE_TAPER_ENABLED", "0")
    assert dd_taper_enabled() is False
    for dd in (0.0, 0.10, 0.15, 0.50):
        assert get_dd_factor(dd) == 1.0


def test_dd_factor_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_DD_TAPER_START", "0.10")
    monkeypatch.setenv("CRYPTO_DD_TAPER_FULL", "0.20")
    monkeypatch.setenv("CRYPTO_DD_TAPER_FLOOR", "0.50")
    assert get_dd_taper_params() == (0.10, 0.20, 0.50)
    assert get_dd_factor(0.10) == 1.0
    assert get_dd_factor(0.20) == pytest.approx(0.50)
    assert get_dd_factor(0.15) == pytest.approx(1.0 - 0.5 * 0.5)  # frac=0.5 → 0.75


def test_dd_factor_floor_clamped_to_unit(monkeypatch):
    # floor>1 은 [0,1] clamp → 사이즈 상향 금지(항상 ≤ 1.0)
    monkeypatch.setenv("CRYPTO_DD_TAPER_FLOOR", "1.5")
    assert get_dd_taper_params()[2] == 1.0
    assert get_dd_factor(0.50) == 1.0


def test_dd_factor_degenerate_full_le_start(monkeypatch):
    # full<=start 퇴화 설정 → 계단함수(dd>=full→floor, else 1.0)
    monkeypatch.setenv("CRYPTO_DD_TAPER_START", "0.15")
    monkeypatch.setenv("CRYPTO_DD_TAPER_FULL", "0.10")
    assert get_dd_factor(0.05) == 1.0
    assert get_dd_factor(0.12) == pytest.approx(0.25)


def test_dd_factor_never_exceeds_one():
    for dd in (0.0, 0.05, 0.10, 0.15, 0.5, 1.0):
        assert get_dd_factor(dd) <= 1.0


# (ii) min 결합 — executor 소비부 semantics(streak vs dd 교차 케이스)
def test_min_combination_streak_dominates(monkeypatch):
    # streak=3 → 0.50, dd=0.10 → 0.625 → min = 0.50 (streak 우세)
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    streak_factor = get_size_multiplier(3)
    dd_factor = get_dd_factor(0.10)
    assert min(streak_factor, dd_factor) == pytest.approx(0.50)


def test_min_combination_dd_dominates(monkeypatch):
    # streak=2 → 0.75, dd=0.15 → 0.25 → min = 0.25 (dd 우세)
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    streak_factor = get_size_multiplier(2)
    dd_factor = get_dd_factor(0.15)
    assert min(streak_factor, dd_factor) == pytest.approx(0.25)


def test_min_combination_no_double_attenuation(monkeypatch):
    # 곱이 아니라 min — 두 factor 모두 <1 이어도 결합값은 더 작은 하나(이중감쇠 아님)
    monkeypatch.setenv("CRYPTO_DRAWDOWN_DAMPER_ENABLED", "1")
    streak_factor = get_size_multiplier(2)   # 0.75
    dd_factor = get_dd_factor(0.10)           # 0.625
    combined = min(streak_factor, dd_factor)
    assert combined == pytest.approx(0.625)
    assert combined > streak_factor * dd_factor  # 곱(0.469)보다 큼 → 이중감쇠 회피 입증
