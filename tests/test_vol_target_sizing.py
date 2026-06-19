"""AB-0027 / IMP-377 D5 — 변동성 타겟팅 사이징 (vol_state 이산 리스크예산 배수) 테스트.

검증: off/observe 무영향(1.0), enforce downside-only(default, size-up 클램프), size-up 옵트인,
clamp [0.40,1.25], env override + 비finite 차단, unknown/None 중립, 이중계산 회피(step function).
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.risk.risk.vol_target_sizing import (
    evaluate_vol_target, get_vol_target_factor, vol_target_sizing_mode,
)


def _snap(vol_state="unknown"):
    return SimpleNamespace(vol_state=vol_state)


# ── mode ─────────────────────────────────────────────────────────────
def test_default_observe(monkeypatch):
    monkeypatch.delenv("CRYPTO_VOL_TARGET_SIZING_MODE", raising=False)
    assert vol_target_sizing_mode() == "observe"


def test_invalid_mode_to_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "xx")
    assert vol_target_sizing_mode() == "off"


# ── off/observe → 1.0 (무영향) ───────────────────────────────────────
def test_off_returns_one(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "off")
    applied, res = get_vol_target_factor(_snap("panic"))
    assert applied == 1.0 and res.factor == 0.55   # factor 계산은 되되 미적용


def test_observe_returns_one_but_computes(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "observe")
    applied, res = get_vol_target_factor(_snap("panic"))
    assert applied == 1.0 and res.factor == 0.55 and res.vol_state == "panic"


# ── enforce downside-only (default) ──────────────────────────────────
def test_enforce_panic_reduces(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.delenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", raising=False)
    assert get_vol_target_factor(_snap("panic"))[0] == 0.55
    assert get_vol_target_factor(_snap("elevated"))[0] == 0.80


def test_enforce_normal_neutral(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    assert get_vol_target_factor(_snap("normal"))[0] == 1.0


def test_enforce_calm_clamped_to_one_by_default(monkeypatch):
    """size-up 서브플래그 OFF(default) → calm 1.15 가 1.0 으로 클램프(Q1 우회 차단)."""
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.delenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", raising=False)
    assert get_vol_target_factor(_snap("calm"))[0] == 1.0


# ── size-up 옵트인 ───────────────────────────────────────────────────
def test_size_up_optin_allows_calm_boost(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", "1")
    assert get_vol_target_factor(_snap("calm"))[0] == 1.15


def test_size_up_optin_does_not_affect_downside(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", "1")
    assert get_vol_target_factor(_snap("panic"))[0] == 0.55   # 하향은 그대로


# ── unknown / None → 1.0 (중립) ──────────────────────────────────────
def test_unknown_neutral(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", "1")
    assert get_vol_target_factor(_snap("unknown"))[0] == 1.0
    assert get_vol_target_factor(_snap("bogus"))[0] == 1.0   # 미지 상태 → unknown
    assert get_vol_target_factor(None)[0] == 1.0


# ── clamp + env override ─────────────────────────────────────────────
def test_clamp_lower_bound(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_FACTOR_PANIC", "0.1")  # < 0.40
    assert get_vol_target_factor(_snap("panic"))[0] == 0.40


def test_clamp_upper_bound(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_FACTOR_CALM", "5.0")   # > 1.25
    assert get_vol_target_factor(_snap("calm"))[0] == 1.25


def test_env_override_valid(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_FACTOR_PANIC", "0.5")
    assert get_vol_target_factor(_snap("panic"))[0] == 0.5


def test_non_finite_env_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_MODE", "enforce")
    monkeypatch.setenv("CRYPTO_VOL_TARGET_FACTOR_PANIC", "nan")
    assert get_vol_target_factor(_snap("panic"))[0] == 0.55   # default
    monkeypatch.setenv("CRYPTO_VOL_TARGET_FACTOR_PANIC", "inf")
    assert get_vol_target_factor(_snap("panic"))[0] == 0.55


# ── evaluate 순수성 (mode 무관 factor 산출) ──────────────────────────
def test_evaluate_pure_regardless_of_mode(monkeypatch):
    monkeypatch.delenv("CRYPTO_VOL_TARGET_SIZING_MODE", raising=False)
    r = evaluate_vol_target(_snap("elevated"))
    assert r.vol_state == "elevated" and r.factor == 0.80
